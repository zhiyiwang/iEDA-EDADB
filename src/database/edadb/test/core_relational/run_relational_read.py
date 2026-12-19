"""Compare two Ordered readers against one closed relational snapshot."""
import argparse
import csv
import os
from pathlib import Path
import socket

from run_relational_p0 import INPUTS, NATIVE_HASH, SB_HASH, SB_INPUTS, check_def, digest, measure, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("sb12", "test10"))
    parser.add_argument("--backend", choices=("duckdb", "sqlite"), default="duckdb")
    for name in ("source", "database", "native", "before", "after", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--reverse", action="store_true")
    args = parser.parse_args()
    require(args.rounds > 0, "expected positive round count")
    combined = args.dataset == "test10"
    inputs, reference = (INPUTS, NATIVE_HASH) if combined else (SB_INPUTS, SB_HASH)
    source = args.source.resolve(strict=True)
    require(source.name in inputs and source.suffix == ".def", "unexpected DEF")
    for filename, expected in inputs.items():
        require(digest(source.parent / filename) == expected, f"wrong input: {filename}")
    require(digest(args.native) == reference, "wrong native DEF")
    database = args.database.resolve(strict=True)
    suffixes = (".wal",) if args.backend == "duckdb" else ("-wal", "-journal", "-shm")
    require(not any(Path(str(database) + suffix).exists() for suffix in suffixes),
            "expected closed, checkpointed database")
    checksum = digest(database)
    binaries = [args.before.resolve(strict=True), args.after.resolve(strict=True)]
    fingerprints = [digest(binary) for binary in binaries]
    require(fingerprints[0] != fingerprints[1], "same executable")
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(SOURCE=str(source.parent), EDADB_BENCH_COMBINED_LEF=str(int(combined)),
                      EDADB_STAGE_TIMING="1", EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")
    directory = args.output.resolve()
    directory.mkdir()
    with (directory / "samples.tsv").open("x") as stream:
        table = csv.writer(stream, delimiter="\t", lineterminator="\n")
        table.writerow(["host", "dataset", "round", "reader", "total_ns", "roots_ns", "Net_ns", "Instance_ns",
                        "max_rss_kib", "binary_sha256", "db_sha256", "def_sha256"])
        for number in range(1, args.rounds + 1):
            for index in ((1, 0) if (number % 2 == 0) != args.reverse else (0, 1)):
                name = ("before", "after")[index]
                label = f"{number}-{name}"
                if args.backend == "sqlite":
                    label = "sqlite-" + label
                output = directory / (label + ".def")
                require(digest(database) == checksum, "input database changed")
                timing, rss = measure(directory, label, binaries[index], "read", source, output, database)
                check_def(output, args.native)
                require(digest(database) == checksum, "database changed during read")
                table.writerow([socket.gethostname(), args.dataset, number, name, timing["total"], timing["roots"],
                                timing["Net"], timing["Instance"], rss, fingerprints[index], checksum, reference])
                stream.flush()
                print(label, "verified", timing["total"] / 1e9, "s", flush=True)


if __name__ == "__main__":
    main()
