"""Pair a DuckDB Net insertion-scan binary with each isolated candidate on test10."""
import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import tempfile

from run_relational_p0 import INPUTS, NATIVE_HASH, check_def, digest, measure, require


def geometry(binary, database, source, vias):
    command = [binary, database, source / "tech.lef", vias, "insertion"]
    result = subprocess.run(command, capture_output=True, text=True)
    require(result.returncode == 0, result.stderr[-600:] + result.stdout[-500:])
    row, = [line.split("\t") for line in result.stdout.splitlines() if line.startswith("NET_GEOMETRY\t")]
    require(row[1] == "insertion" and float(row[2]) > 0, row)
    require("/".join(row[3:8]) == "14002/14001/468703/679431/195517" and row[8] == "3592830451968661197", row)
    return int(round(float(row[2]) * 1e6)), "", "", row[8]


def full(binary, database, source, directory):
    directory.mkdir()
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        output = Path(scratch) / "roundtrip.def"
        timing, rss = measure(directory, "duckdb", binary, "read", source / "15.t10.def", output, database)
        check_def(output, source / "native.def")
    return timing["total"], timing["Net"], rss, NATIVE_HASH


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("binaries", nargs="+", help="stage=path, starting with the reference binary")
    parser.add_argument("--vias", type=Path, help="run the geometry sample instead of the full design")
    parser.add_argument("--tcmalloc", type=Path, help="preload the same tcmalloc library for all candidates")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    paths = {}
    for spec in args.binaries:
        name, binary = spec.split("=", 1)
        require(name.isalnum() and name not in paths, spec)
        paths[name] = Path(binary).resolve(strict=True)
    require(len(paths) >= 2 and args.rounds > 0, "need a baseline, a candidate and at least one pair")
    baseline, *candidates = paths
    source, database = args.source.resolve(), args.database.resolve()
    expected = json.loads((Path(__file__).parent / "results/relational-read/p17/checks.json").read_text())
    inputs = expected["sample" if args.vias else "full"]
    require(digest(database) == inputs["database"], "not the P17 database")
    require(digest(source / "tech.lef") == INPUTS["tech.lef"], "not the test10 LEF")
    if args.vias:
        require(digest(args.vias) == inputs["vias.def"], "wrong Via input")
    else:
        require(digest(source / "15.t10.def") == INPUTS["15.t10.def"], "wrong test10 DEF")
        require(digest(source / "native.def") == NATIVE_HASH, "wrong reference DEF")
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_", "TCMALLOC_", "MALLOC_", "LD_DEBUG")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(LC_ALL="C", SOURCE=str(source), EDADB_BENCH_COMBINED_LEF="1",
                      EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="1",
                      IEDA_EDADB_READ_MODE="ordered", IEDA_EDADB_NET_INSERTION_SCAN="1")
    os.sched_setaffinity(0, {2})
    args.out.mkdir()
    binaries = {name: digest(path) for name, path in paths.items()}
    if args.tcmalloc:
        library = args.tcmalloc.resolve(strict=True)
        fingerprint = digest(library)
        os.environ["LD_PRELOAD"] = str(library)
        for binary in paths.values():
            linked = subprocess.check_output(["ldd", binary], text=True)
            require(str(library) in linked and "not found" not in linked, f"cannot load {library} with {binary}")
    with (args.out / "samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow("candidate round stage total_ns Net_ns rss_KiB digest".split())
        for iteration in range(0 if args.vias else 1, args.rounds + 1):
            start = iteration % len(candidates)
            for candidate in candidates[start:] + candidates[:start]:
                order = [baseline, candidate] if iteration % 2 else [candidate, baseline]
                for stage in order:
                    if args.vias:
                        row = geometry(paths[stage], database, source, args.vias)
                    else:
                        folder = args.out / f"{candidate}-{iteration}-{stage}"
                        row = full(paths[stage], database, source, folder)
                    writer.writerow([candidate, iteration, stage, *row])
                    print(candidate, iteration, stage, row[0] / 1e9, flush=True)
    require(digest(database) == inputs["database"], "database changed")
    require(all(digest(paths[name]) == value for name, value in binaries.items()), "binary changed")
    receipt = dict(host=os.uname().nodename, cpu=2, threads=1, database=inputs["database"],
                   baseline=baseline, rounds=args.rounds, binaries=binaries)
    if args.tcmalloc:
        require(digest(library) == fingerprint, "allocator changed")
        receipt.update(tcmalloc=library.name, tcmalloc_sha256=fingerprint)
    (args.out / "verified.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
