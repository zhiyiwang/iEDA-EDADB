"""Serial P12/P17 comparisons using a single DuckDB executable on test10."""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from run_relational_p0 import INPUTS, NATIVE_HASH, check_def, digest, measure, require


def schedule(rounds, warmup):
    for number in range(0 if warmup else 1, rounds + 1):
        for stage in (("p12", "p17") if number % 2 else ("p17", "p12")):
            yield number, stage


def sample(args, writer):
    expected = None
    for number, stage in schedule(args.rounds, True):
        mode = "insertion" if stage == "p17" else "deferred"
        command = [args.binary, args.database, args.source / "tech.lef", args.vias, mode]
        result = subprocess.run(command, capture_output=True, text=True)
        require(result.returncode == 0, result.stderr[-800:] + result.stdout[-500:])
        row, = [line.split("\t") for line in result.stdout.splitlines() if line.startswith("NET_GEOMETRY\t")]
        counts = "/".join(row[3:8])
        require(counts == "14002/14001/468703/679431/195517" and row[1] == mode and float(row[2]) > 0, row)
        if expected is None:
            expected = row[8]
        require(row[8] == expected, "wire geometry or reference mismatch")
        writer.writerow([number, stage, row[2], counts, expected])
        print(number, stage, row[2], "ms", flush=True)


def full(args, writer):
    source = args.source / "15.t10.def"
    reference = args.source / "native.def"
    require(digest(reference) == NATIVE_HASH and digest(source) == INPUTS[source.name], "wrong test10 inputs")
    require(b"IEDA_EDADB_NET_INSERTION_SCAN" in args.binary.read_bytes(), "missing P17 switch")
    os.environ.update(SOURCE=str(args.source), EDADB_BENCH_COMBINED_LEF="1",
                      EDADB_STAGE_TIMING="1", IEDA_EDADB_READ_MODE="ordered")
    for number, stage in schedule(args.rounds, False):
        os.environ["IEDA_EDADB_NET_INSERTION_SCAN"] = "1" if stage == "p17" else "0"
        directory = args.out / f"{number}-{stage}"
        directory.mkdir()
        with tempfile.TemporaryDirectory(dir=directory) as scratch:
            output = Path(scratch) / "roundtrip.def"
            timing, rss = measure(directory, "duckdb", args.binary, "read", source, output, args.database)
            check_def(output, reference)
        writer.writerow([number, stage, timing["total"], timing["Net"], rss, NATIVE_HASH])
        print("verified", number, stage, timing["total"] / 1e9, timing["Net"] / 1e9, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "database", "source", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--vias", type=Path, help="measure the Net sample instead of the full design")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(LC_ALL="C", EDADB_BENCH_DUCKDB_THREADS="1")
    os.sched_setaffinity(0, {2})
    args.out = args.out.resolve()
    args.out.mkdir()
    args.source = args.source.resolve(strict=True)
    args.binary = args.binary.resolve(strict=True)
    require(args.rounds > 0, "positive round count required")
    require(digest(args.source / "tech.lef") == INPUTS["tech.lef"], "wrong combined LEF")
    database_hash = digest(args.database)
    args.database = Path(shutil.copyfile(args.database, args.out / "snapshot.db"))
    require(digest(args.database) == database_hash, "snapshot copy mismatch")
    metadata = {"host": os.uname().nodename, "cpu": 2, "threads": 1, "rounds": args.rounds,
                "binary": digest(args.binary), "database": database_hash, "tech.lef": INPUTS["tech.lef"]}
    if args.vias:
        metadata["vias.def"] = digest(args.vias)
    else:
        metadata.update({"native.def": NATIVE_HASH, "15.t10.def": INPUTS["15.t10.def"]})
    with (args.out / "samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        if args.vias:
            writer.writerow("round stage geometry_ms counts digest".split())
            sample(args, writer)
        else:
            writer.writerow("round stage total_ns Net_ns rss_KiB def_sha256".split())
            full(args, writer)
    require(digest(args.database) == database_hash, "database changed")
    (args.out / "verified.json").write_text(json.dumps(metadata, indent=2) + "\n")


if __name__ == "__main__":
    main()
