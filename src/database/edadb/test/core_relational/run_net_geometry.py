"""Serial test10 sample: compare Segment storage and the time of Wire restoration independently."""
import argparse
import csv
import os
from pathlib import Path
import subprocess

from run_net_steps import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("sqlite", type=Path)
    parser.add_argument("duckdb", type=Path)
    parser.add_argument("lef", type=Path)
    parser.add_argument("via_def", type=Path)
    args = parser.parse_args()
    cases = [("p12", "pointers", "deferred"), ("p15", "values", "deferred"), ("p16", "pointers", "early")]
    inputs = [args.sqlite, args.duckdb, args.lef, args.via_def]
    hashes = {path: digest(path) for path in inputs}
    expected = None
    env = dict(os.environ, LC_ALL="C", EDADB_BENCH_DUCKDB_THREADS="1")
    with (args.work / "geometry.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["engine", "round", "stage", "ms", "rss_KiB", "counts", "digest",
                         "binary_sha256", "database_sha256", "lef_sha256", "via_def_sha256"])
        for engine in ("sqlite", "duckdb"):
            database = getattr(args, engine)
            for iteration in range(6):
                start = iteration % len(cases)
                order = cases[start:] + cases[:start]
                for stage, layout, mode in (order if iteration % 2 else reversed(order)):
                    binary = args.work / (engine + "-sample") / layout / "net_read"
                    command = ["/usr/bin/time", "-f", "RSS=%M", binary, database, args.lef, args.via_def, mode]
                    result = subprocess.run(command, env=env, text=True, capture_output=True)
                    if result.returncode:
                        raise RuntimeError(result.stderr + result.stdout[-1000:])
                    rss, = [int(line[4:]) for line in result.stderr.splitlines() if line.startswith("RSS=")]
                    row, = [line.split("\t") for line in result.stdout.splitlines() if line.startswith("NET_GEOMETRY\t")]
                    counts = "/".join(row[3:8])
                    if row[1] != mode or not float(row[2]) > 0 or counts != "14002/14001/468703/679431/195517":
                        raise ValueError(row)
                    if expected is not None and row[8] != expected:
                        raise ValueError("geometry mismatch: " + str(row))
                    expected = row[8]
                    writer.writerow([engine, iteration, stage, row[2], rss, counts, expected, digest(binary),
                                     hashes[database], hashes[args.lef], hashes[args.via_def]])
                    stream.flush()
    if any(hashes[path] != digest(path) for path in inputs):
        raise ValueError("inputs changed")


if __name__ == "__main__":
    main()
