#!/usr/bin/env python3
"""Exercise the checked-native block-stream client using original stock subscription bytes."""
import argparse
import base64
import hashlib
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from check import HERE
from check_query import dependencies

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
HEADER = b"X-Iroha-Nonce: fixture\r\n"
OUT_CAP = 33554688


def read_exact(reader, n):
    result = reader.read(n)
    assert len(result) == n, (n, len(result))
    return result


def read_client(reader):
    first, size = read_exact(reader, 2)
    assert first & 0xF0 == 0x80 and size & 0x80
    length = size & 127
    if length == 126:
        length = int.from_bytes(read_exact(reader, 2), "big")
    elif length == 127:
        length = int.from_bytes(read_exact(reader, 8), "big")
    assert length <= 65536
    mask = read_exact(reader, 4)
    payload = read_exact(reader, length)
    return first & 15, bytes(x ^ mask[i % 4] for i, x in enumerate(payload))


def frame(op, payload, final=True):
    n = len(payload)
    header = bytes([op | (128 if final else 0)])
    if n < 126:
        return header + bytes([n]) + payload
    if n <= 65535:
        return header + b"\x7e" + struct.pack("!H", n) + payload
    return header + b"\x7f" + struct.pack("!Q", n) + payload


def upgrade(sock, reader, case, nonce=b"fixture"):
    assert reader.readline() == b"GET /v1/blocks/stream HTTP/1.1\r\n"
    headers = {}
    for line in iter(reader.readline, b"\r\n"):
        name, value = line.rstrip(b"\r\n").split(b":", 1)
        assert name.lower() not in headers
        headers[name.lower()] = value.strip()
    assert headers[b"x-iroha-nonce"] == nonce
    assert headers[b"upgrade"] == b"websocket" and headers[b"connection"] == b"Upgrade"
    assert headers[b"sec-websocket-version"] == b"13"
    assert headers[b"sec-websocket-protocol"] == b"iroha-norito-v1"
    key = headers[b"sec-websocket-key"]
    assert len(base64.b64decode(key, validate=True)) == 16
    if case.startswith("http"):
        sock.sendall(b"HTTP/1.1 " + case[4:].encode() + b" Refused\r\nContent-Type: text/plain\r\nContent-Length: 7\r\n\r\nrefused")
        return False
    accept = base64.b64encode(hashlib.sha1(key + GUID).digest())
    protocol = b"other" if case == "wrong-protocol" else b"iroha-norito-v1"
    if case == "wrong-accept":
        accept = b"not-the-server-challenge"
    response = b"HTTP/1.1 101 Switching Protocols\r\nConnection: keep-alive, Upgrade\r\nUpgrade: WebSocket\r\nSec-WebSocket-Accept: " + accept + b"\r\nSec-WebSocket-Protocol: " + protocol + b"\r\n"
    if case == "extension":
        response += b"Sec-WebSocket-Extensions: permessage-deflate\r\n"
    sock.sendall(response + b"\r\n")
    if case in {"wrong-accept", "wrong-protocol", "extension"}:
        return False
    return True


def serve(listener, case, original, parts):
    sock, _ = listener.accept()
    sock.settimeout(15)
    with sock, sock.makefile("rb") as reader:
        if not upgrade(sock, reader, case):
            return
        assert read_client(reader) == (2, original)
        if case == "message":
            sock.sendall(frame(2, parts[0], False) + frame(9, b"control"))
            assert read_client(reader) == (10, b"control")
            sock.sendall(frame(10, b"ignored") + frame(0, parts[1], False) + frame(0, parts[2]))
            assert read_client(reader) == (8, struct.pack("!H", 1000))
            return
        if case in {"close1008", "close1013"}:
            code = int(case[5:])
            payload = struct.pack("!H", code) + "limit".encode()
            sock.sendall(frame(8, payload))
            assert read_client(reader) == (8, payload)
            return
        invalid = {
            "masked-server": b"\x82\x80",
            "reserved": b"\xc2\x00",
            "continuation": b"\x80\x00",
            "short-extended": b"\x82\x7e\x00\x01",
            "negative-size": b"\x82\x7f" + bytes.fromhex("8000000000000000"),
            "capacity": b"\x82\x7f" + struct.pack("!Q", OUT_CAP + 1),
            "close-length": frame(8, b"x"),
            "close-utf8": frame(8, struct.pack("!H", 1000) + b"\xff"),
        }
        sock.sendall(invalid[case])
        expected = 1009 if case == "capacity" else 1007 if case == "close-utf8" else 1002
        assert read_client(reader) == (8, struct.pack("!H", expected))


def session_server(listener, mode, subscriptions):
    # The peer may send the next block immediately. Send its fragments with an
    # intervening ping on the same connection and require the client's masked pong.
    def second(sock, reader):
        sock.sendall(frame(2, b"frag", False) + frame(9, b"control"))
        assert read_client(reader) == (10, b"control")
        sock.sendall(frame(0, b"mented"))
        assert read_client(reader) == (8, struct.pack("!H", 1000))

    with listener.accept()[0] as first, first.makefile("rb") as reader:
        first.settimeout(10)
        assert upgrade(first, reader, "normal")
        assert read_client(reader) == (2, subscriptions[0])
        first.sendall(frame(2, b"first"))
        if mode == "0":
            second(first, reader)
            return
        if mode == "4":
            assert read_client(reader) == (8, struct.pack("!H", 1000))
            return
        if mode == "1":
            first.sendall(frame(2, b"incomplete", False))
        else:
            code = 1013 if mode == "2" else 1008
            payload = struct.pack("!H", code)
            first.sendall(frame(8, payload))
            assert read_client(reader) == (8, payload)
    with listener.accept()[0] as retry, retry.makefile("rb") as reader:
        retry.settimeout(10)
        if mode == "3":
            assert not upgrade(retry, reader, "http403", b"retry")
            return
        assert upgrade(retry, reader, "normal", b"retry")
        assert read_client(reader) == (2, subscriptions[1])
        second(retry, reader)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kamotsu", type=Path, required=True)
    parser.add_argument("--deps", type=Path, required=True, help="stock Rust target/debug/deps")
    args = parser.parse_args()
    cases = {"message": (0, 0), "http403": (1, 403), "http404": (1, 404), "http429": (1, 429),
             "wrong-accept": (4, 0), "wrong-protocol": (4, 0), "extension": (4, 0),
             "close1008": (2, 1008), "close1013": (2, 1013), "capacity": (5, 1009),
             "close-utf8": (4, 1007)}
    for key in ("masked-server", "reserved", "continuation", "short-extended", "negative-size", "close-length"):
        cases[key] = (4, 1002)
    parts = [b"original", bytes(range(200)), bytes(range(256)) * 257]
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as pool:
        deps = args.deps.resolve(strict=True)
        reference = Path(tmp) / "reference"
        subprocess.run(["rustc", "--edition=2024", HERE / "block_stream_reference.rs", *dependencies(deps),
                        "-L", f"dependency={deps}", "-o", reference], check=True)
        package = HERE / "block_stream"
        subprocess.run([args.kamotsu.resolve(strict=True), "--package", package, "build"], check=True)
        probe = package / "target/debug/block_stream_probe"
        for i, (case, (state, code)) in enumerate(cases.items()):
            height = (1, 2, 255, 256, 2**64-1)[i % 5]
            original = subprocess.check_output([reference, str(height)])
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.listen()
                sock.settimeout(15)
                url = f"http://127.0.0.1:{sock.getsockname()[1]}"
                ready = pool.submit(serve, sock, case, original, parts)
                out = Path(tmp) / case
                result = subprocess.run([probe, url, str(height), out], input=HEADER,
                                        stdout=subprocess.PIPE, check=True, timeout=20)
                ready.result(timeout=15)
                expected = b"".join(parts) if case == "message" else b""
                assert list(map(int, result.stdout.splitlines())) == [state, code, len(expected)], (case, result.stdout)
                if expected:
                    assert out.read_bytes() == expected
                else:
                    assert not out.exists()
                print(case, "ok")
        originals = [subprocess.check_output([reference, str(h)]) for h in (255, 256)]
        for number, case in enumerate(("continuous", "interrupted-message", "capacity-retry", "permission-revoked", "wrong-height")):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                sock.listen()
                sock.settimeout(15)
                url = f"http://127.0.0.1:{sock.getsockname()[1]}"
                ready = pool.submit(session_server, sock, str(number), originals)
                subprocess.run([probe, url, "255", "-", str(number)], check=True, timeout=30)
                ready.result(timeout=15)
                print(case, "ok")
    print(f"{len(cases)} single-block and 5 persistent-session loopback cases matched")


if __name__ == "__main__":
    main()
