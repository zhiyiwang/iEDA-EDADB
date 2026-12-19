"""Run each complete Release comparison serially on the assigned host."""
import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import time

from run_test10_layers import INPUTS, NATIVE_HASH, check_def, run
from summarize_sb12_layers import records, stages
from summarize_superblue12 import digest, log, require

HOSTS = ("cherry13", "cherry05", "cherry09", "cherry10", "cherry11")
MATCHED_HOSTS = ("cherry04", *HOSTS[1:])
SB_INPUTS = {
    "tech.lef": "db11fe742dc7a6c76b149d65e52a863fa3c7af6f04c72d4302d9f611025222b9",
    "cells.lef": "7b73e19944e9a64b420d139c2faedb351706ceeee7e14c48077b8384945d0245",
    "floorplan.def": "5a4d27c0e144d69fb8f8cac26120f117bf718542cdcc4d449a27c912fc81b18b",
}
SB_HASH = "df87396ecbe7c5cf32eb04072aba29017c749b008d2e023c42d3cd22fd35f4d7"
COLUMNS = ("total", "init", "schema", "begin", "roots", "commit", "inside_other", "outside",
           "schema.begin", "schema.tables", "schema.commit", "Instance", "Net", "Pin", "SpecialNet")


def measure(directory, name, binary, mode, source, output, db=None):
    run(directory, name, binary, mode, source, output, db)
    if mode != "native" and not name.startswith("sqlite"):
        subprocess.run(["grep", "-aFxq", "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1",
                        directory / (name + ".log")], check=True)
    rss, = [int(line.split()[-1]) for line in (directory / (name + ".time")).read_text().splitlines()
            if "Maximum resident set size" in line]
    if mode == "native":
        elapsed = log(directory, name)
        return [({"total": elapsed["def_" + op] * 1000}, rss) for op in ("read", "write")]
    return stages(records(directory / (name + ".log")), mode), rss


def benchmark(root, dataset, number, source, binaries):
    directory = root / dataset / str(number)
    directory.mkdir(parents=True)
    combined = dataset == "test10"
    os.environ.update(SOURCE=str(source.parent), EDADB_BENCH_COMBINED_LEF=str(int(combined)))
    reference = NATIVE_HASH if combined else SB_HASH
    native = directory / "native.def"
    rows = []

    def record(engine, mode, table, timing, size, checksum):
        times, rss = timing
        rows.append([dataset, number, engine, mode, table, size, rss,
                     *[times.get(key, "NA") for key in COLUMNS], checksum, reference])

    native_times = measure(directory, "native", binaries["sqlite"], "native", source, native)
    require(digest(native) == reference, f"wrong native output: {native}")
    reopened = directory / "reopened.def"
    measure(directory, "reopen", binaries["sqlite"], "native", native, reopened)
    check_def(reopened, native)
    for operation, timing in zip(("read", "write"), native_times):
        record("native", operation, "native", timing, native.stat().st_size, reference)

    writers = ["sqlite", "baseline", "p0"] if number % 2 else ["p0", "baseline", "sqlite"]
    paired = "baseline" if number % 4 in (1, 2) else "p0"
    for writer in writers:
        db = directory / (writer + ".db")
        require(not db.exists(), f"expected a new database: {db}")
        timing = measure(directory, writer + "-write", binaries[writer], "write", source,
                         directory / (writer + "-unused.def"), db)
        checksum = digest(db)
        record(writer, "write", writer, timing, db.stat().st_size, checksum)
        readers = [writer]
        if writer == paired:
            readers = ["baseline", "p0"] if number % 2 else ["p0", "baseline"]
        for reader in readers:
            label = reader + "-read-" + writer
            output = directory / (label + ".def")
            timing = measure(directory, label, binaries[reader], "read", source, output, db)
            check_def(output, native)
            require(digest(db) == checksum, f"database changed during read: {db}")
            record(reader, "read", writer, timing, db.stat().st_size, checksum)
    temporary = directory / "measurements.tmp"
    with temporary.open("x") as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(["dataset", "round", "engine", "mode", "file_origin", "output_bytes",
                        "max_rss_kib", *[key + "_ns" for key in COLUMNS], "file_sha256", "def_sha256"])
        table.writerows(rows)
    temporary.rename(directory / "verified.tsv")
    print(time.strftime("%F %T"), "VERIFIED", dataset, number, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sb12", "test10", "sqlite", "baseline", "p0", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--round", type=int, choices=range(1, len(HOSTS) + 1),
                        help="Run only this host's assigned round; omit for five serial rounds on cherry13")
    args = parser.parse_args()
    host = socket.gethostname().split(".")[0]
    require(host == HOSTS[(args.round or 1) - 1] or (args.round == 1 and host == MATCHED_HOSTS[0]),
            f"wrong host for this round: {host}")
    root = args.out.resolve()
    root.mkdir(exist_ok=True)
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(EDADB_STAGE_TIMING="1", EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")
    binaries = {name: getattr(args, name).resolve(strict=True) for name in ("sqlite", "baseline", "p0")}
    manifest = {"host": host, "binaries": {str(path): digest(path) for path in binaries.values()}, "inputs": {}}
    sources = {}
    for dataset, files, design in [("sb12", SB_INPUTS, "floorplan.def"), ("test10", INPUTS, "15.t10.def")]:
        base = getattr(args, dataset).resolve(strict=True)
        for name, expected in files.items():
            require(digest(base / name) == expected, f"wrong input: {base / name}")
            manifest["inputs"][str(base / name)] = expected
        sources[dataset] = base / design
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        metadata = root / "manifest.json"
        if metadata.exists():
            require(json.loads(metadata.read_text()) == manifest, "inputs or binaries changed")
        else:
            metadata.write_text(json.dumps(manifest, indent=2) + "\n")
        numbers = [args.round] if args.round else range(1, len(HOSTS) + 1)
        for dataset, source in sources.items():
            for number in numbers:
                if not (root / dataset / str(number) / "verified.tsv").exists():
                    benchmark(root, dataset, number, source, binaries)


if __name__ == "__main__":
    main()
