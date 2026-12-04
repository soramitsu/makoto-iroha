"""Compare signed parameter and asset-definition queries and their complete results with Rust."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check import HERE, rust_sdk


def dependencies(deps):
    crate = rust_sdk(deps)
    index = deps.parent / ".fingerprint"
    owners = json.loads((index / crate.stem[3:] / "lib-iroha.json").read_text())["deps"]
    result = ["--extern", f"iroha={crate}"]
    for _, name, _, digest in owners:
        if name in ("norito", "iroha_version", "iroha_torii_shared"):
            fingerprint = digest.to_bytes(8, "little").hex()
            found = next(p for p in index.glob(f"{name}-*/lib-{name}") if p.read_text().strip() == fingerprint)
            result.extend(["--extern", f"{name}={deps}/lib{found.parent.name}.rlib"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True)
    parser.add_argument("--kamotsu", type=Path, required=True)
    args = parser.parse_args()
    deps = args.deps.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="makoto-iroha-query-") as tmp:
        root = Path(tmp).resolve()
        subprocess.run(["rustc", "--edition=2024", HERE / "query_reference.rs", *dependencies(deps),
                        "-L", f"dependency={deps}", "-o", root / "reference"], check=True)
        (root / "src").mkdir()
        shutil.copyfile(HERE / "query_driver.mkt", root / "src/main.mkt")
        path = json.dumps(os.path.relpath(HERE.parent, root))
        norito = json.dumps(os.path.relpath(HERE.parent.parent / "norito", root))
        (root / "Kamotsu.toml").write_text(
            '[package]\nname = "query_probe"\nversion = "0.1.0"\nedition = "2027"\n'
            '[toolchain]\nmakoto="0.1.0"\n[capabilities]\nio=true\n'
            f'[dependencies]\niroha={{path={path}}}\nnorito={{path={norito}}}\n'
        )
        subprocess.run([args.kamotsu.resolve(strict=True), "--package", root, "build"], check=True)
        for index in (0, 1, 126, 127, 128, 253):
            subprocess.run([root / "reference", root, str(index)], check=True)
            subprocess.run([root / "target/debug/query_probe"], cwd=root, check=True)
        print("Eighteen signed query wires matched Rust. Six sets of definitions, Parameters, holdings and typed absences matched, including selector, HTTP status, error code and checksum substitutions.")


if __name__ == "__main__":
    main()
