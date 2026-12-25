"""Replay the same Ordered SELECTs, varying field consumption or Column probes."""
import argparse
import csv
import os
from pathlib import Path
import subprocess
from time import strftime

from run_sb12_ablation import check_inputs
from run_sb12_methods import ENGINES, HERE, digest

from paired_dataset import CELLS, DIGEST, NULLS, QUERY_HASH, ROW_COUNT, ROWS, STRING_BYTES

STEPS = ("prepare", "cursor", "nulls", "borrowed", "scalar", "m6", "m7")


def replay(args, engine, variant, *, field_hash=True):
    probe = variant in ("m6", "m7")
    binary = args.builds / (variant if probe else "base" if field_hash else "perf")
    mode = "scalar" if probe else variant
    command = ["taskset", "-c", args.cpu, binary, engine, mode,
               args.databases / f"{engine}.db", args.sql / f"1-{engine}.sql", str(len(ROWS)), str(ROW_COUNT)]
    run = subprocess.run(command, env=dict(os.environ, SB12_QUERY_TIMING="1"), text=True, capture_output=True)
    if run.returncode:
        raise RuntimeError(f"{command}: {run.stderr}")
    name, stage, init, seconds, cpu, io, file_bytes, *counts = run.stdout.strip().split("\t")
    if file_bytes != "0":
        raise ValueError("expected SQL replay, not sequential file read")
    rows, cells, nulls, strings, checksum = map(int, counts)
    expected = (0, 0) if mode == "prepare" else (ROW_COUNT, CELLS)
    if (name, stage) != (engine, mode) or (rows, cells) != expected:
        raise ValueError(run.stdout)
    if mode not in ("prepare", "cursor") and nulls != NULLS:
        raise ValueError("wrong NULL count: " + run.stdout)
    if not field_hash and checksum != 14695981039346656037:
        raise ValueError("performance replay unexpectedly hashed values")
    if mode in ("scalar", "borrowed", "vector") and (strings != STRING_BYTES or field_hash and checksum != DIGEST):
        raise ValueError("wrong value digest: " + run.stdout)
    lines = [line.split("\t") for line in run.stderr.splitlines()]
    queries = [(int(index), int(elapsed), int(count)) for tag, index, elapsed, count in lines if tag == "SQL_NS"]
    if [(index, count) for index, _, count in queries] != list(enumerate(ROWS if rows else [0] * len(ROWS), 1)):
        raise ValueError(f"{variant}: query sequence or cardinality mismatch")
    values = {op: (int(value), int(calls)) for tag, op, value, calls in lines if tag.startswith("SB_")}
    column, calls = values.get("column", (0, 0))
    if calls != (cells if probe else 0):
        raise ValueError("Column probe count mismatch")
    samples = sum(value for value, _ in values.values()) if variant == "m6" else 0
    if probe and not column:
        raise ValueError("empty Column probe")
    return [init, seconds, cpu, io, *counts, calls, samples, column if variant == "m6" else 0,
            column if variant == "m7" else 0], queries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "databases", "builds", "sql", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--no-probes", action="store_true", help="Only run D0–D4 and DuckDB vector")
    args = parser.parse_args()
    check_inputs(args.source, args.databases)
    for engine in ENGINES:
        if digest(args.sql / f"1-{engine}.sql") != QUERY_HASH[engine]:
            raise ValueError("SQL differs from archived SB12 Ordered capture")
    args.out.mkdir()
    with (args.out / "db.tsv").open("x") as summary, (args.out / "sql.tsv").open("x") as detail:
        totals = csv.writer(summary, delimiter="\t", lineterminator="\n")
        queries = csv.writer(detail, delimiter="\t", lineterminator="\n")
        header = ["round", "backend", "variant"]
        totals.writerow([*header, "init_s", "read_s", "cpu_s", "read_bytes", "rows", "cells", "nulls",
                         "string_bytes", "digest", "calls", "samples", "hits", "exclusive_ns"])
        queries.writerow([*header, "query", "elapsed_ns", "rows"])
        for index in range(5):
            for engine in ENGINES if index % 2 == 0 else ENGINES[::-1]:
                modes = (STEPS[:5] if args.no_probes else STEPS) + (("vector",) if engine == "duckdb" else ())
                modes = modes[index:] + modes[:index]
                if index % 2:
                    modes = modes[::-1]
                for variant in modes:
                    prefix = [index + 1, engine, variant]
                    values, per_query = replay(args, engine, variant)
                    totals.writerow([*prefix, *values])
                    queries.writerows([*prefix, *row] for row in per_query)
                    summary.flush()
                    detail.flush()
                    print(strftime("%T"), *prefix, values[1], flush=True)
    check_inputs(args.source, args.databases)


if __name__ == "__main__":
    main()
