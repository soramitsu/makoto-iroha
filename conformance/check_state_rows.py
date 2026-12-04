"""Compare all signed HTTP fields and returned bytes of a real Rust and native State-row request."""

import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from threading import Thread

from check import HERE, rust_sdk


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        headers = {k.lower(): self.headers.get_all(k) for k in self.headers
                   if k.lower().startswith("x-iroha-") or k.lower() in ("accept", "content-type", "content-length")}
        body = self.rfile.read(int(self.headers["content-length"]))
        self.server.requests.append((self.command, self.path, headers, body))
        response = (self.server.root / "response").read_bytes()
        self.send_response(self.server.status)
        self.send_header("Content-Type", self.server.mime)
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


def write_batch(root, positions):
    packed = bytearray()
    ends = bytearray([len(positions)])
    for table, key in positions:
        packed.extend(table.encode("ascii"))
        table_end = len(packed)
        packed.extend(key)
        ends.extend(struct.pack("<HH", table_end, len(packed)))
    (root / "packed").write_bytes(packed)
    (root / "ends").write_bytes(ends)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True)
    parser.add_argument("--kamotsu", type=Path, required=True)
    args = parser.parse_args()
    deps = args.deps.resolve(strict=True)
    lib = rust_sdk(deps)
    index = deps.parent / ".fingerprint"
    extern = ["--extern", f"iroha={lib}"]
    for _, name, _, digest in json.loads((index / lib.stem[3:] / "lib-iroha.json").read_text())["deps"]:
        if name in ("tokio", "norito", "toml"):
            matched = next(p for p in index.glob(f"{name}-*/lib-{name}")
                           if p.read_text().strip() == digest.to_bytes(8, "little").hex())
            extern.extend(["--extern", f"{name}={deps}/lib{matched.parent.name}.rlib"])
    with tempfile.TemporaryDirectory(prefix="makoto-state-rows-") as tmp:
        root = Path(tmp).resolve()
        subprocess.run(["rustc", "--edition=2024", HERE / "state_rows_reference.rs", *extern,
                        "-L", f"dependency={deps}", "-o", root / "reference"], check=True)
        package = json.dumps(os.path.relpath(HERE.parent, root))
        (root / "src").mkdir()
        shutil.copyfile(HERE / "state_rows_driver.mkt", root / "src/main.mkt")
        (root / "Kamotsu.toml").write_text(
            '[package]\nname="row_probe"\nversion="0.1.0"\nedition="2027"\n'
            '[toolchain]\nmakoto="0.1.0"\n[capabilities]\nio=true\n'
            f'[dependencies]\niroha={{path={package}}}\n')
        subprocess.run([args.kamotsu.resolve(strict=True), "--package", root, "build"], check=True)
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            server.root, server.requests = root, []
            server.status, server.mime = 200, "application/x-norito"
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                native = [root / "target/debug/row_probe", origin]
                vectors = [(2, "world.runtime_selection", b""), (19, "world.assets", bytes(range(256))),
                           (2**64 - 1, "A_9." * 64, bytes(range(256)) * 16)]
                for height, table, key in vectors:
                    (root / "table").write_text(table)
                    (root / "key").write_bytes(key)
                    server.requests.clear()
                    subprocess.run([root / "reference", root, origin, str(height)], check=True, timeout=30)
                    [(method, path, headers, body)] = server.requests
                    assert set(headers) == {"accept", "content-type", "content-length", "x-iroha-account",
                                            "x-iroha-nonce", "x-iroha-timestamp-ms", "x-iroha-signature"}
                    assert all(len(values) == 1 for values in headers.values())
                    assert path == f"/v1/ledger/state-proof/{height}" and method == "POST"
                    assert json.loads(body) == {"rows": [{"table": table, "key_hex": key.hex()}]}
                    nonce = base64.urlsafe_b64decode(headers["x-iroha-nonce"][0])
                    assert len(nonce) == 12
                    (root / "input").write_bytes(struct.pack("<QQ", int(headers["x-iroha-timestamp-ms"][0]), height) + nonce)
                    result = subprocess.run(native, cwd=root, capture_output=True, timeout=30, check=True)
                    assert server.requests == [server.requests[0]] * 2
                    assert bytes(map(int, result.stdout.splitlines())) == (root / "response").read_bytes()
                # Verify the signed 32-position entity and the inclusive 64 KiB Torii body cap.
                batch_native = [*native, "batch"]
                full = [(chr(97 + i), bytes(3983 if i == 7 else 4096)) for i in range(8)]
                for positions in ([("world.assets", bytes([i])) for i in range(32)], full):
                    write_batch(root, positions)
                    server.requests.clear()
                    subprocess.run([root / "reference", root, origin, "2", "batch"], check=True, timeout=90)
                    [(method, path, headers, body)] = server.requests
                    assert json.loads(body) == {"rows": [{"table": t, "key_hex": k.hex()} for t, k in positions]}
                    if positions == full:
                        assert len(body) == 65536
                    nonce = base64.urlsafe_b64decode(headers["x-iroha-nonce"][0])
                    (root / "input").write_bytes(struct.pack("<QQ", int(headers["x-iroha-timestamp-ms"][0]), 2) + nonce)
                    result = subprocess.run(batch_native, cwd=root, capture_output=True, timeout=90, check=True)
                    assert server.requests == [server.requests[0]] * 2
                    assert bytes(map(int, result.stdout.splitlines())) == (root / "response").read_bytes()
                write_batch(root, [*full[:-1], ("h0", full[-1][1])])
                server.requests.clear()
                refused = subprocess.run(batch_native, cwd=root, capture_output=True, timeout=30)
                assert refused.returncode == 1 and not refused.stdout and not server.requests

                for status, mime in ((403, "application/x-norito"), (503, "application/x-norito"), (200, "application/json")):
                    server.status, server.mime = status, mime
                    result = subprocess.run(native, cwd=root, capture_output=True, timeout=30)
                    assert result.returncode == 1 and not result.stdout
            finally:
                server.shutdown()
                thread.join()
        print("Three complete signed requests matched the stock Rust AccountClient, including an empty key, "
              "a 4096-byte key, and maximum height. Two signed batches matched for 32 positions and an exact 64 KiB body. A 65,537-byte body was refused before sending. Both readers returned identical original Norito bytes. "
              "Makoto refused 403, 503 and wrong media type.")


if __name__ == "__main__":
    main()
