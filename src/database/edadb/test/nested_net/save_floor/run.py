"""Preflight by default. Run the serial matrix only in a confirmed quiet window."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
from statistics import median
import subprocess
import sys

HERE = Path(__file__).resolve().parent
CPU = 2
BYTES = 726155
DIGEST = "b2a8ade6f7e74f620491f56914a34d8fb89dd3efe957e4dc3ec4a42d50104c5e"
ROUTES = ("close", "fsync", "sqlite", "duckdb")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def output(*args):
    return subprocess.check_output(args, text=True, timeout=60).strip()


def utc():
    return datetime.now(timezone.utc).isoformat()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("binary", "duck_sql", "native_def", "new_directory"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--window-confirmed", action="store_true",
                        help="operator has reserved this window; no whole-design timing")
    args = parser.parse_args()
    binary, cli, fixture, work = (path.resolve() for path in
                                  (args.binary, args.duck_sql, args.native_def, args.new_directory))
    if platform.node() != "cherry13" or CPU not in os.sched_getaffinity(0):
        raise ValueError("expected cherry13 and CPU 2")
    if not work.is_relative_to("/tmp") or work.exists() or not work.parent.is_dir():
        raise ValueError("provide a new directory under an existing /tmp parent")
    if (work.parent.stat().st_dev != Path("/tmp").stat().st_dev or
            output("findmnt", "-n", "-o", "FSTYPE", "-T", work.parent) != "ext4"):
        raise ValueError("expected the local /tmp ext4 filesystem")
    if not os.access(binary, os.X_OK) or not os.access(cli, os.X_OK):
        raise ValueError("missing writer or duck-sql")
    if fixture.stat().st_size != BYTES or sha(fixture) != DIGEST:
        raise ValueError("wrong canonical DEF")
    version = output("taskset", "-c", str(CPU), cli, ":memory:", "SELECT version()")
    if version != "v1.5.6":
        raise ValueError(f"unexpected DuckDB: {version}")
    if not args.window_confirmed:
        print(f"READY {fixture.name} {BYTES} B {DIGEST}; NO samples started")
        return

    deps = output("ldd", binary)
    libraries = [Path(line.split()[2]).resolve() for line in deps.splitlines()
                 if line.strip().startswith(("libduckdb.so ", "libsqlite3.so."))]
    if len(libraries) != 2:
        raise ValueError("cannot identify writer's SQLite and DuckDB libraries")
    manifest = {"host": platform.node(), "kernel": platform.release(), "cpu": CPU,
                "cpu_model": next(line.split(":", 1)[1].strip() for line in
                                  Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")),
                "filesystem": output("findmnt", "-n", "-o", "TARGET,SOURCE,FSTYPE,OPTIONS", "-T", work.parent),
                "work": str(work), "input": str(fixture), "payload_bytes": BYTES,
                "duckdb": version, "sqlite_verifier": sqlite3.sqlite_version,
                "warmups": 1, "measured_rounds": 8, "started_utc": utc(),
                "git_head": output("git", "-C", HERE, "rev-parse", "HEAD"),
                "sha256": {str(path): sha(path) for path in
                           (binary, cli, *libraries, fixture, HERE / "save.cpp", HERE / "run.py",
                            HERE / "verify.py", HERE.parent / "first-write/commands.tsv")}}
    work.mkdir(mode=0o700)
    files = work / "files"
    files.mkdir(mode=0o700)
    sync_dir(work.parent)
    sync_dir(work)
    times = {route: [] for route in ROUTES}
    pin = ["taskset", "-c", str(CPU)]
    with (work / "samples.tsv").open("x", buffering=1) as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(("round", "position", "route", "time_ns", "file_bytes",
                        "verified_payload_bytes", "verified_sha256"))
        for index in range(9):
            for position, offset in enumerate((0, 1, 3, 2)):
                route = ROUTES[(index - 1 + offset) % 4]
                dest = files / f"{index}-{route}"
                elapsed = int(output(*pin, binary, route, fixture, dest))
                physical = dest.stat().st_size
                size, digest = output(*pin, sys.executable, HERE / "verify.py", route, dest, cli).split("\t")
                if (int(size), digest) != (BYTES, DIGEST) or elapsed <= 0:
                    raise ValueError(f"failed sample: {dest}")
                table.writerow((index, position + 1, route, elapsed, physical, size, digest))
                if index:
                    times[route].append(elapsed)
    manifest["finished_utc"] = utc()
    manifest["samples_sha256"] = sha(work / "samples.tsv")
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for route, durations in times.items():
        print(f"{route}: median {median(durations) / 1e6:.3f} ms "
              f"[{min(durations) / 1e6:.3f}, {max(durations) / 1e6:.3f}]")


if __name__ == "__main__":
    main()
