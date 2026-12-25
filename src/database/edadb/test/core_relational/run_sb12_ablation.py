"""Five paired read-only SB12 rounds on fixed snapshots; no per-field clocks in M9."""
import argparse
import csv
import os
from pathlib import Path
import subprocess
import tempfile
from time import strftime

from build_sb12_probe import NET_VARIANTS, PIN_VARIANTS
from run_sb12_methods import ENGINES, HERE, METHODS, digest, measurements


def check_inputs(source, databases):
    manifest = HERE / "results/sb12-layers/read-inputs.sha256"
    expected = {Path(name).name: sha for sha, name in
                (line.split() for line in manifest.read_text().splitlines())}
    paths = [source / name for name in ("tech.lef", "cells.lef", "floorplan.def")]
    paths.extend(databases / (engine + ".db") for engine in ENGINES)
    for path in paths:
        if digest(path) != expected[path.name]:
            raise ValueError(f"unexpected SB12 input: {path}")
    return expected["native.def"]


def run_read(args, engine, method, binary, expected, directory, stop=None):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) and key != "LD_PRELOAD"}
    from paired_dataset import INPUT_FILES, TEST10
    if TEST10:
        env["EDADB_BENCH_COMBINED_LEF"] = "1"
    env.update(SOURCE=str(args.source), INPUT=str(args.source / INPUT_FILES[-1]),
               DB=str(args.databases / (engine + ".db")), MODE="read", EDADB_STAGE_TIMING="1",
               IEDA_EDADB_READ_MODE="ordered", EDADB_BENCH_DUCKDB_THREADS="1")
    directory.mkdir()
    partial = (method in NET_VARIANTS and method != "restore") or method in ("n0", "n1")
    if stop:
        env["SB12_STOP"] = stop
        partial = stop != "r5"
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        output = Path(scratch) / "export.def"
        script = HERE / "physical_roundtrip.tcl"
        if partial:
            source = script.read_text()
            export = '        def_save -path $::env(OUTPUT)\n'
            if source.count(export) != 1:
                raise ValueError("unexpected verification script")
            script = directory / "partial.tcl"
            script.write_text(source.replace(export, ""))
        command = ["/usr/bin/time", "-v", "-o", "read.time", "taskset", "-c", args.cpu,
                   binary, "-v", "-script", script]
        log = Path(scratch) / "read.log"
        with log.open("xb") as stream:
            try:
                subprocess.run(command, cwd=directory, env=dict(env, OUTPUT=str(output)),
                               stdout=stream, stderr=subprocess.STDOUT, check=True)
            finally:
                stream.flush()
                with (directory / "read.log").open("wb") as compact:
                    subprocess.run(["grep", "-aE", "^(EDADB_STAGE|EDADB_DETAIL|ELAPSED_US|SB_|M9_|ROUND_COMPLETE)",
                                    log], stdout=compact, env={"LC_ALL": "C"}, check=True)
        log = directory / "read.log"
        if not partial and digest(output) != expected:
            raise ValueError(f"DEF mismatch: {directory}")
        if stop:
            return log
        timing, counts, values = measurements(log, "read", method if method in METHODS else "baseline")
        if args.net:
            marker, = [line for line in log.read_text().splitlines() if line.startswith("M9_NET\t")]
            _, nets, refs, ordered = marker.split("\t")
            if (nets, refs) != ("1293413", "4767082") or (method in ("sorted", "restore") and ordered != "1"):
                raise ValueError(f"unexpected Net statistics: {marker}")
            timing["net_counts"] = (nets, refs, ordered)
    return timing, counts, values


def pin_record(directory, method, timing):
    lines = (directory / "read.log").read_text().splitlines()
    marker, = [line for line in lines if line.startswith("M9_NETPIN\t")]
    nets, refs, checksum, load, sort, restore = map(int, marker.split("\t")[1:])
    if (nets, refs) != (1293413, 4767082) or (checksum == 0) != (method == "n0"):
        raise ValueError(f"unexpected pin references: {marker}")
    if load <= 0 or load + sort + restore > timing["Net"]:
        raise ValueError(f"invalid Net timing: {marker}")
    complete = method in ("n2", "n2-vector")
    if complete:
        if min(sort, restore) <= 0:
            raise ValueError(f"missing sort or restore: {marker}")
    elif sort or restore:
        raise ValueError(f"partial run did not stop after load: {marker}")
    vector_cells = 0
    if method == "n2-vector":
        vector, = [line for line in lines if line.startswith("M9_NETVECTOR\t")]
        reads = list(map(int, vector.split("\t")[1:]))
        if reads != [refs] * 3:
            raise ValueError(f"unexpected vector read counts: {vector}")
        vector_cells = sum(reads)
    return dict(load_ns=load, sort_ns=sort, restore_ns=restore, nets=nets, refs=refs,
                digest=checksum, total_ns=timing["total"] if complete else "-", vector_cells=vector_cells)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "databases", "builds", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cpu", default="2")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--net", action="store_true", help="Measure adapter.root.Net for the four Net builds")
    scope.add_argument("--pins", action="store_true", help="Compare N0/N1/N2 over the same Net load interval")
    scope.add_argument("--pin-vector", action="store_true", help="Pair N2 and N2-vector full DuckDB reads")
    args = parser.parse_args()
    for name in ("source", "databases", "builds", "out"):
        setattr(args, name, getattr(args, name).resolve())
    expected = check_inputs(args.source, args.databases)
    engines = ENGINES
    if args.pin_vector:
        engines, variants, report = ("duckdb",), ("n2", "n2-vector"), "pin-vector.tsv"
    elif args.pins:
        variants, report = PIN_VARIANTS, "pins.tsv"
    elif args.net:
        variants, report = NET_VARIANTS, "net.tsv"
    else:
        variants, report = METHODS, "commands.tsv"
    binaries = {(engine, method): args.builds / f"{engine}-{method}/iEDA"
                for engine in engines for method in variants}
    hashes = {key: digest(binary) for key, binary in binaries.items()}
    args.out.mkdir()
    counts_by_engine = {}
    checksums = set()
    with (args.out / report).open("x") as commands, (args.out / "probes.tsv").open("x") as probes:
        totals = csv.writer(commands, delimiter="\t", lineterminator="\n")
        samples = csv.writer(probes, delimiter="\t", lineterminator="\n")
        keys = ("total", "roots", "Net", "init", "inside_other", "outside")
        header = ["round", "backend", "method"]
        columns = ["Net_ns", "nets", "refs", "sorted"] if args.net else [key + "_ns" for key in keys]
        if args.pins or args.pin_vector:
            columns = ["load_ns", "sort_ns", "restore_ns", "nets", "refs", "digest", "total_ns"]
            if args.pin_vector:
                columns.append("vector_cells")
        totals.writerow([*header, *columns, "binary_sha256", "def_sha256"])
        samples.writerow([*header, "operation", "calls", "hits", "exclusive_ns", "seconds"])
        for index in range(5):
            offset = index % len(variants)
            methods = variants[offset:] + variants[:offset]
            if index >= 3 and not args.pin_vector:
                methods = methods[::-1]
            for engine in engines if index % 2 == 0 else engines[::-1]:
                for method in methods:
                    key = engine, method
                    directory = args.out / f"{index + 1}-{engine}-{method}"
                    print(strftime("%T"), directory.name, flush=True)
                    timing, counts, values = run_read(args, engine, method, binaries[key], expected, directory)
                    if args.pins or args.pin_vector:
                        record = pin_record(directory, method, timing)
                        if method != "n0":
                            checksums.add(record["digest"])
                            if len(checksums) != 1:
                                raise ValueError(f"NetPinRef checksum mismatch: {directory}")
                        totals.writerow([index + 1, engine, method, *(record[name] for name in columns), hashes[key],
                                         expected if method in ("n2", "n2-vector") else "-"])
                        commands.flush()
                        print(f"  verified Net load {record['load_ns'] / 1e9:.3f} s", flush=True)
                        continue
                    if args.net:
                        totals.writerow([index + 1, engine, method, timing["Net"], *timing["net_counts"],
                                         hashes[key], expected if method == "restore" else "-"])
                        commands.flush()
                        print(f"  verified Net {timing['Net'] / 1e9:.3f} s", flush=True)
                        continue
                    if counts and counts_by_engine.setdefault(engine, counts) != counts:
                        raise ValueError(f"probe call counts differ: {directory}")
                    prefix = [index + 1, engine, method]
                    totals.writerow([*prefix, *(timing[key] for key in keys), hashes[key], expected])
                    for operation, value in values.items():
                        sampled = method == "m6"
                        elapsed = timing["roots"] * value / sum(values.values()) if sampled else value
                        samples.writerow([*prefix, operation, counts[operation], value if sampled else "",
                                          "" if sampled else value, f"{elapsed / 1e9:.9f}"])
                    commands.flush()
                    probes.flush()
                    print(f"  verified {timing['total'] / 1e9:.3f} s", flush=True)
    check_inputs(args.source, args.databases)


if __name__ == "__main__":
    main()
