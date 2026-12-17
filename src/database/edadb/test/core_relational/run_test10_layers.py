"""Serial ISPD19 test10 runs using the same iEDA executables and timers as SB12."""
import argparse
import csv
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from summarize_sb12_layers import diagnostic, records, split_read, stages
from summarize_superblue12 import digest, log, require

HERE = Path(__file__).resolve().parent
NATIVE_HASH = "aece6252030b08d49082ea98267819ec56dabe33c31f85c56c12d567aef96bee"
FAMILIES = {"iRow": 1281, "iInstSD": 899404, "iPinSD": 3221, "iSlotSD": 0, "iNetSD": 895253}
INPUTS = {
    "tech.lef": "2a5df0db471b7b824e9052fadbe11ee64ea1ecfc549a43df0e8941b90e607de4",
    "15.t10.def": "55fa7f30709861b8fc10b9a30af1fedd8b969878ffcc2d191559a8e7cac341c6",
}


def run(directory, name, binary, mode, source, output, database=None, cpu=None, trace=False):
    print(time.strftime("%F %T"), directory.name, name, flush=True)
    require(shutil.disk_usage(directory).free > 32 * 2**30, "less than 32 GiB free")
    command = ["/usr/bin/time", "-v", "-o", name + ".time"]
    if trace:
        command.extend(["strace", "-f", "-qq", "--seccomp-bpf", "-e", "trace=fsync,fdatasync",
                        "-yy", "-ttt", "-T", "-o", name + ".sync"])
    if cpu is not None:
        command.extend(["taskset", "-c", str(cpu)])
    command.extend([str(binary), "-v", "-script", str(HERE / "physical_roundtrip.tcl")])
    env = dict(os.environ, MODE=mode, INPUT=str(source), OUTPUT=str(output), DB=str(database))
    with (directory / (name + ".log")).open("xb") as stream:
        subprocess.run(command, cwd=directory, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)
    print(log(directory, name), flush=True)


def check_def(path, reference):
    require(path.stat().st_size == reference.stat().st_size, f"size mismatch: {path}")
    subprocess.run(["cmp", str(reference), str(path)], check=True)


def update_report(root):
    temporary = root / "summary.md.tmp"
    with temporary.open("w") as stream:
        subprocess.run([sys.executable, HERE / "report_test10_layers.py", root], stdout=stream, check=True)
    temporary.replace(root / "summary.md")


def baseline(root, number, binaries, existing_native=False):
    directory = root / str(number)
    directory.mkdir(exist_ok=existing_native)
    native = directory / "native.def"
    source = root / "15.t10.def"
    if not existing_native:
        run(directory, "native", binaries["sqlite"], "native", source, native)
    log(directory, "native")
    require(digest(native) == NATIVE_HASH, "unexpected native DEF")
    if number > 1:
        check_def(native, root / "1/native.def")
    reopened = directory / "reopened.def"
    run(directory, "reopen", binaries["sqlite"], "native", native, reopened)
    check_def(reopened, native)
    engines = ["sqlite", "duckdb"] if number % 2 else ["duckdb", "sqlite"]
    if os.environ.get("TEST10_DUCKDB_FIRST") == "1":
        engines.reverse()
    for engine in engines:
        database = directory / (engine + ".db")
        output = directory / (engine + ".def")
        require(not database.exists(), f"not a new database: {database}")
        run(directory, engine + "-write", binaries[engine], "write", source, output, database)
        run(directory, engine + "-read", binaries[engine], "read", source, output, database)
        check_def(output, native)
    summarize(root, number)


def summarize(root, rounds):
    reference = digest(root / "1/native.def")
    require(reference == NATIVE_HASH, "wrong native DEF")
    header = ["round", "backend", "mode", "total_ns", "max_rss_kib", "output_bytes", "def_sha256"]
    result = []
    for number in range(1, rounds + 1):
        directory = root / str(number)
        for label in ("native", "reopened", "sqlite", "duckdb"):
            require(digest(directory / (label + ".def")) == reference, f"mismatch: {number}/{label}")
        log(directory, "reopen")
        for engine in ("native", "sqlite", "duckdb"):
            for mode in ("read", "write"):
                label = engine if engine == "native" else engine + "-" + mode
                path = directory / (label + ".log")
                rss, = [int(line.split()[-1]) for line in path.with_suffix(".time").read_text().splitlines()
                        if "Maximum resident set size" in line]
                if engine == "native":
                    times = {"total": log(directory, label)["def_" + mode] * 1000}
                    output = directory / "native.def"
                else:
                    times = stages(records(path), mode)
                    output = directory / (engine + ".db")
                    if len(header) == 7:
                        header.extend(key + "_ns" for key in times if key != "total")
                result.append([number, engine, mode, times.pop("total"), rss, output.stat().st_size,
                               reference, *times.values()])
    with (root / "stages.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        for row in result:
            writer.writerow(row + [""] * (len(header) - len(row)))


def write_probes(root, probe):
    folder = root / "probe"
    folder.mkdir()
    for engine in ("duckdb", "sqlite"):
        database = folder / (engine + ".db")
        output = folder / (engine + ".def")
        binary = probe / engine / "iEDA"
        run(folder, engine + "-write", binary, "write", root / "15.t10.def", output, database, trace=True)
        run(folder, engine + "-read", binary, "read", root / "15.t10.def", output, database)
        check_def(output, root / "1/native.def")
    with (root / "diagnostic.tsv").open("w") as stream:
        diagnostic(folder, expected=NATIVE_HASH, output=csv.writer(stream, delimiter="\t", lineterminator="\n"))


def split_probes(root, split):
    folder = root / "split"
    folder.mkdir()
    for number in range(1, 4):
        for engine in (["sqlite", "duckdb"] if number % 2 else ["duckdb", "sqlite"]):
            name = f"{number}-{engine}"
            output = folder / (name + ".def")
            run(folder, name, split / engine / "iEDA", "read", root / "15.t10.def", output,
                root / "probe" / (engine + ".db"), cpu=2)
            check_def(output, root / "1/native.def")
            with (folder / (name + ".log")).open("rb") as stream:
                queries = b"".join(line.split(b"\t", 1)[1] for line in stream if line.startswith(b"SB_SQL\t"))
            require(b"iRegWire" in queries and b"point_list" in queries, "missing wire or point scan")
            path = folder / (engine + ".sql")
            if number == 1:
                path.write_bytes(queries)
            require(path.read_bytes() == queries, f"SQL changed in {name}")
    with (root / "idb-read.tsv").open("w") as stream:
        split_read(folder, FAMILIES, NATIVE_HASH, csv.writer(stream, delimiter="\t", lineterminator="\n"))


def replay_queries(root, probe):
    folder = root / "replay"
    folder.mkdir()
    with (folder / "queries.tsv").open("w") as stream:
        subprocess.run([probe / "replay", root / "probe/duckdb.db", root / "probe/duckdb-read.log"],
                       cwd=folder, stdout=stream, check=True)
    with (root / "operators.tsv").open("w") as stream:
        subprocess.run([sys.executable, HERE / "summarize_sb12_layers.py", "replay", folder], stdout=stream, check=True)


def read_cost(root):
    queries = [line.split("\t", 2) for line in (root / "replay/queries.tsv").read_text().splitlines()]
    sql = [row[2] for row in queries]
    tables = [re.search(r' FROM "([^"]+)"', query)[1] for query in sql]
    for engine in ("sqlite", "duckdb"):
        statements = (root / "split" / (engine + ".sql")).read_text().splitlines()
        require(tables == [re.search(r' FROM "([^"]+)"', query)[1] for query in statements], engine)
    require(sql == (root / "split/duckdb.sql").read_text().splitlines(), "DuckDB SELECTs differ")
    total = sum(int(row[1]) for row in queries)
    require(any(name.startswith("iNetSD_") and int(row[1]) == 30315719
                for name, row in zip(tables, queries)), "Net segment count mismatch")
    orders = [("file", "cursor", "scalar", "vector"), ("vector", "scalar", "cursor", "file"),
              ("scalar", "vector", "file", "cursor")]
    reference = None
    with (root / "db-read.tsv").open("x") as stream:
        stream.write("round\tengine\tmode\tinit_s\tread_s\tcpu_s\tread_bytes\tfile_bytes\trows\tcells\tnulls\tstring_bytes\tdigest\n")
        for number, modes in enumerate(orders, 1):
            for engine in (["sqlite", "duckdb"] if number % 2 else ["duckdb", "sqlite"]):
                for mode in modes:
                    if engine == "sqlite" and mode == "vector":
                        continue
                    print(time.strftime("%F %T"), number, engine, mode, flush=True)
                    row = subprocess.check_output(["taskset", "-c", "2", root / "db-read", engine, mode,
                                                   root / "probe" / (engine + ".db"), root / "split" / (engine + ".sql"),
                                                   str(len(queries)), str(total)], text=True)
                    stream.write(f"{number}\t{row}")
                    stream.flush()
                    if mode == "file":
                        require(int(row.split("\t")[6]) == (root / "probe" / (engine + ".db")).stat().st_size,
                                f"incomplete sequential read: {engine}")
                    elif mode != "cursor":
                        values = row.strip().split("\t")[7:]
                        reference = reference or values
                        require(reference == values, f"field digest differs: {number}/{engine}/{mode}")
    with (root / "chunk-read.txt").open("x") as stream:
        subprocess.run(["taskset", "-c", "2", root / "chunk", root / "probe/duckdb.db", root / "split/duckdb.sql",
                        str(len(queries)), *reference], stdout=stream, check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=1, help="final round, inclusive (default: 1)")
    parser.add_argument("--existing-native", action="store_true")
    parser.add_argument("--phase", choices=["baseline", "probe", "split", "sql", "cost", "diagnose"], default="baseline")
    options = parser.parse_args()
    if not 1 <= options.first <= options.last:
        parser.error("expected 1 <= first <= last")
    root = options.directory.resolve()
    os.environ.update(SOURCE=str(root), EDADB_BENCH_COMBINED_LEF="1", EDADB_STAGE_TIMING="1",
                      EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")
    binaries = {name: Path(os.environ[name.upper() + "_BIN"]).resolve() for name in ("sqlite", "duckdb")}
    for filename, expected in INPUTS.items():
        require(digest(root / filename) == expected, f"wrong input: {filename}")
    manifest = "".join(f"{digest(path)}  {path}\n" for path in [*binaries.values(), *(root / name for name in INPUTS)])
    marker = root / "inputs.sha256"
    if marker.exists():
        require(marker.read_text() == manifest, "input or binary changed")
    else:
        marker.write_text(manifest)
    if options.phase == "baseline":
        for number in range(options.first, options.last + 1):
            baseline(root, number, binaries, options.existing_native and number == options.first)
            update_report(root)
        return
    require(digest(root / "1/native.def") == NATIVE_HASH, "wrong native DEF")
    probe = Path(os.environ["PROBE_DIR"]).resolve()
    split = Path(os.environ["SPLIT_DIR"]).resolve()
    tools = [base / engine / "iEDA" for base in (probe, split) for engine in binaries]
    tools.extend([root / "chunk", root / "db-read", probe / "replay"])
    fingerprints = "".join(f"{digest(path)}  {path}\n" for path in tools)
    marker = root / "tools.sha256"
    if marker.exists():
        require(marker.read_text() == fingerprints, "diagnostic executable changed")
    else:
        marker.write_text(fingerprints)
    if options.phase in ("probe", "diagnose"):
        write_probes(root, probe)
        update_report(root)
    if options.phase in ("split", "diagnose"):
        split_probes(root, split)
        update_report(root)
    if options.phase in ("sql", "diagnose"):
        replay_queries(root, probe)
    if options.phase in ("cost", "diagnose"):
        read_cost(root)
        update_report(root)


if __name__ == "__main__":
    main()
