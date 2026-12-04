"""Compare bounded native Torii GETs with the Iroha Rust SDK on loopback."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread

HERE = Path(__file__).resolve().parent
BODY = bytes(range(256)) * 4


class Fixture(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = self.headers.get("Content-Length")
        if self.path != "/v1/query" or length != "5" or self.rfile.read(5) != b"query" or self.headers.get("Content-Type") != "application/x-norito":
            self.send_error(400)
            return
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.send_header("Content-Type", "application/x-norito")
        self.end_headers()
        self.wfile.write(BODY)

    def do_GET(self):
        mode = self.path.removeprefix("/v1/fixture/")
        self.server.requests.append((mode, self.headers.get("X-Iroha-Nonce")))
        self.close_connection = True
        status = int(mode) if mode.isdecimal() else {
            "plain-403": 403, "plain-404": 404, "oversize-503": 503,
            "ambiguous-404": 404, "status-304": 304,
        }.get(mode, 200)
        self.send_response(status)
        self.send_header("Connection", "close")
        mime = "text/plain" if mode.startswith("plain-") or mode == "mime" else "application/x-norito"
        self.send_header("Content-Type", mime)
        if mode == "oversize-503":
            self.send_header("Content-Length", str(len(BODY) + 1))
            self.end_headers()
            return
        if mode == "ambiguous-404":
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if status == 307:
            self.send_header("Location", "/v1/fixture/fixed")
        body = {"empty": b"", "oversize": BODY + b"x", "chunk-oversize": BODY + b"x"}.get(mode, BODY)
        if mode in {"chunked", "chunk-oversize", "chunk-truncated"}:
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for offset in range(0, len(body), 37):
                chunk = body[offset:offset + 37]
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            if mode != "chunk-truncated":
                self.wfile.write(b"0\r\n\r\n")
        else:
            self.send_header("Content-Length", str(len(body) + int(mode == "truncated")))
            self.end_headers()
            self.wfile.write(body)


def rust_sdk(deps):
    for lib in sorted(deps.glob("libiroha-*.rlib"), key=lambda p: p.stat().st_mtime, reverse=True):
        info = deps / (lib.stem.removeprefix("lib") + ".d")
        if info.is_file() and "crates/iroha/src/lib.rs" in info.read_text():
            return lib
    raise ValueError("build iroha --lib in the Iroha Rust workspace first")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True, help="Rust workspace target/debug/deps")
    parser.add_argument("--kamotsu", type=Path, required=True)
    args = parser.parse_args()
    deps = args.deps.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="makoto-iroha-http-") as temp:
        root = Path(temp).resolve()
        subprocess.run(["rustc", "--edition=2024", HERE / "reference.rs", "--extern",
                        f"iroha={rust_sdk(deps)}", "-L", f"dependency={deps}",
                        "-o", root / "reference"], check=True)
        (root / "src").mkdir()
        shutil.copyfile(HERE / "driver.mkt", root / "src/main.mkt")
        package = json.dumps(os.path.relpath(HERE.parent, root))
        (root / "Kamotsu.toml").write_text(
            '[package]\nname = "transport_probe"\nversion = "0.1.0"\nedition = "2027"\n'
            '[toolchain]\nmakoto = "0.1.0"\n[capabilities]\nio = true\n'
            f'[dependencies]\niroha = {{ path = {package} }}\n'
        )
        subprocess.run([args.kamotsu.resolve(strict=True), "--package", root, "build"], check=True)
        peer = root / "target/debug/transport_probe"
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            server.requests = []
            server_thread = Thread(target=server.serve_forever)
            server_thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                accepted = {"empty": b"", "fixed": BODY, "chunked": BODY}
                modes = [*accepted, "oversize", "chunk-oversize", "truncated",
                         "chunk-truncated", "307", "404", "429", "503"]
                for mode in modes:
                    path = "/v1/fixture/" + mode
                    rust = subprocess.run([root / "reference", origin + path], capture_output=True, timeout=20)
                    native = subprocess.run([peer, origin, path], capture_output=True, timeout=20)
                    expected = 0 if mode in accepted else 1
                    if (rust.returncode, native.returncode) != (expected, expected):
                        raise AssertionError(f"{mode}: Rust {rust.returncode}, Makoto {native.returncode}, expected {expected}")
                    if bytes(map(int, native.stdout.splitlines())) != rust.stdout or rust.stdout != accepted.get(mode, b""):
                        raise AssertionError(f"{mode}: response body mismatch")
                if server.requests != [(mode, None) for mode in modes for _ in range(2)]:
                    raise AssertionError("different target, extra dispatch, or unexpected credential")
                for mode in modes:
                    split = subprocess.run([peer, origin, "/v1/fixture/" + mode, "s"], capture_output=True, timeout=20)
                    if split.returncode != (0 if mode in accepted else 1) or bytes(map(int, split.stdout.splitlines())) != accepted.get(mode, b""):
                        raise AssertionError(f"{mode}: two-buffer transfer differed")
                post = subprocess.run([peer, origin, "/v1/query", "p"], capture_output=True, timeout=20)
                if post.returncode or bytes(map(int, post.stdout.splitlines())) != BODY:
                    raise AssertionError("signed-body POST transport lost the request or response")
                signed = subprocess.run([peer, origin, "/v1/fixture/fixed", "1"], capture_output=True, timeout=20)
                if signed.returncode or bytes(map(int, signed.stdout.splitlines())) != BODY or server.requests[-1] != ("fixed", "fixture"):
                    raise AssertionError("Makoto lost the signed request header or response")
                wrong_type = subprocess.run([peer, origin, "/v1/fixture/mime"], capture_output=True, timeout=20)
                if wrong_type.returncode != 1 or wrong_type.stdout:
                    raise AssertionError("Makoto accepted an unexpected media type")
                before = len(server.requests)
                typed = {**{m: (200, v) for m, v in accepted.items()},
                         "plain-403": (403, b""), "plain-404": (404, b""),
                         "oversize-503": (503, b""), "429": (429, b"")}
                failures = ["mime", "307", "status-304", "ambiguous-404", "oversize",
                            "chunk-oversize", "truncated", "chunk-truncated"]
                for mode in [*typed, *failures]:
                    probe = subprocess.run([peer, origin, "/v1/fixture/" + mode, "r"],
                                           capture_output=True, timeout=20)
                    if mode in typed:
                        status, body = typed[mode]
                        if probe.returncode or list(map(int, probe.stdout.splitlines())) != [status, *body]:
                            raise AssertionError(f"{mode}: signed status/body mismatch")
                    elif probe.returncode != 1 or probe.stdout:
                        raise AssertionError(f"{mode}: rejected response exposed to reader")
                blocked = [(origin, "u"), (f"http://localhost:{server.server_port}", "r")]
                for target, option in blocked:
                    probe = subprocess.run([peer, target, "/v1/fixture/fixed", option],
                                           capture_output=True, timeout=20)
                    if probe.returncode != 1 or probe.stdout:
                        raise AssertionError("unsigned or remote plaintext signed GET accepted")
                if server.requests[before:] != [(mode, "fixture") for mode in [*typed, *failures]]:
                    raise AssertionError("wrong signed request count, target or account headers")
                print(f"{len(typed) + len(failures) + len(blocked)} signed status, body and origin cases passed.")
                print(f"{len(modes)} body and status cases matched Rust. Both buffer layouts matched. Signed header, POST and media-type checks passed.")
            finally:
                server.shutdown()
                server_thread.join()


if __name__ == "__main__":
    main()
