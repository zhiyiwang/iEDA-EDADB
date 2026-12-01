"""Separate paired native-save + sync diagnostic. Never part of the native denominator."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

from run import BYTES, CPU, DIGEST, HERE, output, sha, sync_dir, utc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    parser.add_argument("--window-confirmed", action="store_true", required=True)
    args = parser.parse_args()
    work = args.new_directory.resolve()
    if (platform.node() != "cherry13" or CPU not in os.sched_getaffinity(0)
            or not work.is_relative_to("/tmp") or work.parent.stat().st_dev != Path("/tmp").stat().st_dev
            or output("findmnt", "-n", "-o", "FSTYPE", "-T", work.parent) != "ext4"):
        raise ValueError("expected cherry13 /tmp ext4 and CPU 2")
    root = Path(output("git", "-C", HERE, "rev-parse", "--show-toplevel"))
    baseline = json.loads((root / "scripts/edadb/performance/duckdb-filler/results/full-comparison/manifest.json").read_text())
    native = baseline["binaries"]["native"]
    binary = Path(native["path"])
    design = root / "scripts/design/sky130_gcd"
    source = design / "result/iPL_filler_result.def"
    driver = HERE / "native_sync.tcl"
    if sha(binary) != native["sha256"] or sha(source) != baseline["input_sha256"] or baseline["canonical_sha256"] != DIGEST:
        raise ValueError("native binary or fixture mismatch")
    env = dict(os.environ, WORKSPACE=str(design), CONFIG_DIR=str(design / "iEDA_config"),
               FOUNDRY_DIR=str(root / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
               INPUT_DEF=str(source), DESIGN_TCL_SCRIPT_DIR=str(design / "script"),
               TCL_SCRIPT_DIR=str(design / "script"), NETLIST_FILE="/dev/null", SDC_FILE="/dev/null",
               SPEF_FILE="/dev/null", SAVE_FLOOR_WINDOW="confirmed", SAVE_FLOOR_PYTHON=sys.executable)
    env.pop("LD_PRELOAD", None)
    work.mkdir(mode=0o700)
    files = work / "files"
    files.mkdir(mode=0o700)
    sync_dir(work.parent)
    sync_dir(work)
    started = utc()
    raw = work / "native-sync.tsv"
    with raw.open("x", buffering=1) as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(("round", "def_save_us", "posix_sync_ns", "save_to_sync_ack_us", "verified_bytes", "verified_sha256"))
        for index in range(9):
            dest = files / f"{index}.def"
            log = work / f"{index}.log"
            with log.open("x") as capture:
                subprocess.run(["taskset", "-c", str(CPU), binary, "-script", driver], cwd=work,
                               env=dict(env, OUTPUT_DEF=str(dest)), stdout=capture, stderr=subprocess.STDOUT,
                               check=True, timeout=120)
            (metrics,) = re.findall(r"^NATIVE_SYNC\t(\d+)\t(\d+)\t(\d+)$", log.read_text(), re.M)
            save_us, sync_ns, total_us = map(int, metrics)
            size, digest = dest.stat().st_size, sha(dest)
            if not (0 < save_us < total_us and 0 < sync_ns <= (total_us - save_us + 1) * 1000
                    and (size, digest) == (BYTES, DIGEST)):
                raise ValueError(f"failed timing or payload check: {log}")
            table.writerow((index, *metrics, size, digest))
    metadata = dict(started_utc=started, finished_utc=utc(), host=platform.node(), cpu=CPU, work=str(work),
                    filesystem=output("findmnt", "-n", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS", "-T", work),
                    warmups=1, formal=8, native=native, source=str(source), python=sys.executable,
                    sha256={str(path): sha(path) for path in (source, driver, Path(__file__), HERE / "run.py", raw)})
    (work / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")


if __name__ == "__main__":
    main()
