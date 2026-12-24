"""Run one serial SB12 baseline / sampling / direct-timing comparison on both backends."""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from summarize_sb12_layers import SAMPLES, records, stages

HERE = Path(__file__).resolve().parent
METHODS = ("baseline", "m6", "m7")
ENGINES = ("sqlite", "duckdb")
OPERATIONS = ("adapter", "core", "statement", "column", "bind", "step", "reset", "flush", "open")


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            checksum.update(block)
    return checksum.hexdigest()


def measurements(path, mode, method):
    lines = records(path)
    timing = stages(lines, mode)
    probes = [row for row in lines if row[0].startswith("SB_")]
    label = {"baseline": None, "m6": "SB_SAMPLE", "m7": "SB_DIRECT"}[method]
    expected = list(OPERATIONS) if label else []
    if [row[1] for row in probes] != expected or any(row[0] != label for row in probes):
        raise ValueError(f"unexpected probe output in {path}: {probes}")
    counts = {row[1]: int(row[3]) for row in probes}
    values = {row[1]: int(row[2]) for row in probes}
    if label and (min(values.values()) < 0 or not values["adapter"] or not values["core"]):
        raise ValueError(f"invalid measurements: {path}")
    return timing, counts, values


def run_pair(directory, binary, env, method, expected, cpu):
    directory.mkdir()
    results = {}
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        database = Path(temp) / "design.db"
        output = Path(temp) / "export.def"
        for mode in ("write", "read"):
            print(directory.name, mode, flush=True)
            command = ["/usr/bin/time", "-v", "-o", mode + ".time", "taskset", "-c", cpu,
                       binary, "-v", "-script", HERE / "physical_roundtrip.tcl"]
            log = directory / (mode + ".log")
            with log.open("xb") as stream:
                subprocess.run(command, cwd=directory, env=dict(env, MODE=mode, DB=str(database), OUTPUT=str(output)),
                               stdout=stream, stderr=subprocess.STDOUT, check=True)
            results[mode] = measurements(log, mode, method)
            print(f"  {results[mode][0]['total'] / 1e9:.3f} s", flush=True)
        if digest(output) != expected:
            raise ValueError(f"DEF differs from native: {directory}")
        print("  DEF verified", flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builds", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--round", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--cpu", default="2")
    args = parser.parse_args()
    source = Path(os.environ["SOURCE"]).resolve(strict=True)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) and key != "LD_PRELOAD"}
    env.update(SOURCE=str(source), INPUT=str(source / "floorplan.def"), EDADB_STAGE_TIMING="1",
               IEDA_EDADB_READ_MODE="ordered", EDADB_BENCH_DUCKDB_THREADS="1")
    with SAMPLES.open() as stream:
        expected = next(csv.DictReader(stream, delimiter="\t"))["def_sha256"]
    inputs = {Path(name).name: sha for sha, name in
              (line.split() for line in (HERE / "results/sb12-layers/read-inputs.sha256").read_text().splitlines())}
    for name in ("tech.lef", "cells.lef", "floorplan.def"):
        if digest(source / name) != inputs[name]:
            raise ValueError(f"unexpected input: {name}")
    out = args.output.resolve()
    out.mkdir()
    offset = args.round - 1
    methods = METHODS[offset:] + METHODS[:offset]
    engines = ENGINES if args.round % 2 else ENGINES[::-1]
    previous = {}
    with (out / "commands.tsv").open("x") as commands, (out / "probes.tsv").open("x") as probes:
        totals = csv.writer(commands, delimiter="\t", lineterminator="\n")
        samples = csv.writer(probes, delimiter="\t", lineterminator="\n")
        keys = ("total", "roots", "init", "schema", "begin", "commit", "inside_other", "outside")
        header = ["round", "backend", "method", "mode"]
        totals.writerow([*header, *(key + "_ns" for key in keys), "binary_sha256", "def_sha256"])
        samples.writerow([*header, "operation", "calls", "hits", "exclusive_ns", "seconds"])
        for engine in engines:
            for method in methods:
                name = f"{engine}-{method}"
                binary = (args.builds / name / "iEDA").resolve(strict=True)
                sha = digest(binary)
                pair = run_pair(out / name, binary, env, method, expected, args.cpu)
                for mode, (timing, counts, values) in pair.items():
                    prefix = [args.round, engine, method, mode]
                    totals.writerow([*prefix, *(timing[key] for key in keys), sha, expected])
                    if not counts:
                        continue
                    if previous.setdefault((engine, mode), counts) != counts:
                        raise ValueError(f"M6/M7 call counts differ: {engine} {mode}")
                    for operation, value in values.items():
                        if method == "m6":
                            seconds = timing["roots"] * value / sum(values.values()) / 1e9
                            samples.writerow([*prefix, operation, counts[operation], value, "", f"{seconds:.9f}"])
                        else:
                            samples.writerow([*prefix, operation, counts[operation], "", value, f"{value / 1e9:.9f}"])
                commands.flush()
                probes.flush()


if __name__ == "__main__":
    main()
