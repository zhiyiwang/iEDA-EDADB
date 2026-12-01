"""Relink the DuckDB Release product with one verified core change from the Pin baseline."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from net_window import build as previous


HEADER = "include/edadb/backend/duckdb/DbManager4Duckdb.h"
VARIANTS = {
    "start-one": "11794dc978b17442e53e8e30048f34ba66c56672e409f0610fba5c728624d58e",
    "explore-block": "35d8a1baefcb55f5d018a323d4a6a3617eaae1079c8eae93c778125ad714c1c5",
    "guarded-block": "31e18ac2d9d50a5600f9ea39635f9091cd9a78fa0d2fdfeb245801ab1cd1f8d8",
}


def build(out, variant):
    control = HERE.parent / "pin_batch/results/build-duckdb.json"
    record = previous.load(control)
    accepted = Path("/tmp/pin-batch-duck-v1")
    if previous.load(accepted / "build.json") != record or previous.sha(accepted / "iEDA") != record["binary_sha256"]:
        raise ValueError("Pin baseline missing or changed")
    hashes = previous.core_hashes(previous.CORE)
    changed = {name for name in hashes.keys() | record["snapshot"].keys() if hashes.get(name) != record["snapshot"].get(name)}
    if changed - {HEADER}:
        raise ValueError(f"Unexpected core changes: {changed}")
    if previous.sha(previous.WRITER) != record["writer_sha256"] or previous.sha(previous.SCHEMA) != record["schema_sha256"]:
        raise ValueError("Adapter/schema changed")
    source = Path(tempfile.mkdtemp(prefix="storage-block-src-", dir="/tmp"))
    for tree in ("include", "src"):
        shutil.copytree(previous.CORE / tree, source / tree)
    shutil.copyfile(previous.WRITER, source / previous.WRITER.name)
    header = source / HEADER
    header.write_bytes(previous.git(previous.CORE, "show", f"{record['core']}:{HEADER}"))
    if previous.core_hashes(source) != record["snapshot"]:
        raise ValueError("Temporary source does not match the Pin baseline")
    patch = HERE / "evidence" / f"{variant}.diff"
    subprocess.run(["git", "apply", "--no-index", str(patch)], cwd=source, check=True)
    hashes = previous.core_hashes(source)
    if hashes != dict(record["snapshot"], **{HEADER: VARIANTS[variant]}):
        raise ValueError("Reconstructed source differs from the measured variant")
    previous.FINAL_WRITER = record["writer_sha256"]
    previous.build_product("duckdb", out, source, hashes, 4)
    manifest = out / "build.json"
    result = previous.load(manifest)
    result["reference_sha256"] = record["binary_sha256"]
    result["pin_build_sha256"] = previous.sha(control)
    manifest.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--variant", choices=VARIANTS, default="start-one")
    args = parser.parse_args()
    build(args.out.resolve(), args.variant)
