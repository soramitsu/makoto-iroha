"""Compare complete signed FindRoles and FindPermissionsByAccountId requests with Rust."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from check import HERE
from check_query import dependencies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deps", type=Path, required=True)
    parser.add_argument("--kamotsu", type=Path, required=True)
    args = parser.parse_args()
    deps = args.deps.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="makoto-iroha-query-") as tmp:
        root = Path(tmp).resolve()
        subprocess.run(["rustc", "--edition=2024", HERE / "authority_reference.rs", *dependencies(deps),
                        "-L", f"dependency={deps}", "-o", root / "reference"], check=True)
        (root / "src").mkdir()
        shutil.copyfile(HERE / "authority_driver.mkt", root / "src/main.mkt")
        path = json.dumps(os.path.relpath(HERE.parent, root))
        norito = json.dumps(os.path.relpath(HERE.parent.parent / "norito", root))
        (root / "Kamotsu.toml").write_text(
            '[package]\nname = "query_probe"\nversion = "0.1.0"\nedition = "2027"\n'
            '[toolchain]\nmakoto="0.1.0"\n[capabilities]\nio=true\n'
            f'[dependencies]\niroha={{path={path}}}\nnorito={{path={norito}}}\n'
        )
        subprocess.run([args.kamotsu.resolve(strict=True), "--package", root, "build"], check=True)
        for index in (0, 1, 126, 127, 128, 253):
            (root / "index").write_bytes(bytes([index]))
            subprocess.run([root / "reference", root, str(index)], check=True)
            subprocess.run([root / "target/debug/query_probe"], cwd=root, check=True)
        print("Twelve signed authority queries matched Rust. All complete, continued, substituted-column and damaged role and permission response cases agreed.")


if __name__ == "__main__":
    main()
