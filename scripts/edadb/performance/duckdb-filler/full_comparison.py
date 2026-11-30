"""Rerun native DEF, historical Lookup, and current Lookup/Ordered on Sky130 filler."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    engines = ("native", "sqlite_before", "sqlite", "duckdb_before", "duckdb")
    for engine in engines:
        parser.add_argument("--" + engine.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--duck-sql", type=Path, required=True, help="net_identity/duck_sql.cpp, same DuckDB library")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    binaries = {name: getattr(args, name).resolve(strict=True) for name in engines}
    root = Path(__file__).resolve().parents[4]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    workspace = root / "scripts/design/sky130_gcd"
    source = workspace / "result/iPL_filler_result.def"
    script = root / "scripts/edadb/performance/benchmark.tcl"
    environment = dict(os.environ, WORKSPACE=str(workspace), CONFIG_DIR=str(workspace / "iEDA_config"),
                       FOUNDRY_DIR=str(root / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
                       DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"), TCL_SCRIPT_DIR=str(workspace / "script"),
                       INPUT_DEF=str(source), NETLIST_FILE="/dev/null", SDC_FILE="/dev/null",
                       SPEF_FILE="/dev/null", EDADB_STAGE_TIMING="0")
    for key in ("LD_PRELOAD", "IEDA_EDADB_READ_MODE", "EDADB_BENCH_DUCKDB_THREADS"):
        environment.pop(key, None)
    manifest = dict(host=socket.gethostname(), cpu=2, warmup=1, formal=5, input_sha256=digest(source),
                    input_bytes=source.stat().st_size, benchmark_sha256=digest(script),
                    runner_sha256=digest(Path(__file__)), raw_logs=str(output),
                    binaries={key: dict(path=str(path), sha256=digest(path)) for key, path in binaries.items()})
    reference = output / "0-native-native.def"
    duck_sql = args.duck_sql.resolve(strict=True)
    index_ddl = []

    def duck_query(database, statement):
        return subprocess.check_output(["taskset", "-c", "2", duck_sql, database, statement], text=True).strip()

    routes = ("native", "sqlite_before", "duckdb_before_default", "sqlite", "duckdb_before", "duckdb")
    with (output / "samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("round", "route", "phase", "mode", "elapsed_us", "export_sha256"))
        for number in range(6):
            offset = number % len(routes)
            for route in routes[offset:] + routes[:offset]:
                engine = "duckdb_before" if route.endswith("_default") else route
                modes = ["lookup", "ordered"] if route in ("sqlite", "duckdb") else ["lookup"]
                if route == "duckdb":
                    modes.append("lookup_indexed")
                if number % 2:
                    modes.reverse()
                operations = [("native", "native")] if route == "native" else [
                    ("write", "writer"), *(("read", mode) for mode in modes)]
                database = output / f"{number}-{route}.db"
                for phase, mode in operations:
                    label = f"{number}-{route}-{mode}"
                    export = output / (label + ".def")
                    log = output / (label + ".log")
                    target = database
                    if mode == "lookup_indexed":
                        target = output / f"{number}-{route}-indexed.db"
                        shutil.copyfile(database, target)
                        if len(index_ddl) != 13:
                            raise ValueError("Expected 13 full parent-key indexes")
                        result = duck_query(target, "SET threads=1; BEGIN; " + "; ".join(index_ddl)
                                            + "; COMMIT; SELECT count(*) FROM duckdb_indexes()")
                        if result != "13":
                            raise ValueError(f"Unexpected explicit DuckDB index count: {result}")
                    settings = dict(environment, PERF_MODE=phase, EDADB_DB_PATH=str(target), OUTPUT_DEF=str(export))
                    single = engine.startswith("duckdb") and not route.endswith("_default")
                    if single:
                        settings["EDADB_BENCH_DUCKDB_THREADS"] = "1"
                    if phase == "read" and route in ("sqlite", "duckdb"):
                        settings["IEDA_EDADB_READ_MODE"] = mode.split("_")[0]
                    if phase == "write" and database.exists():
                        raise ValueError(f"Not a fresh database: {database}")
                    (target if phase == "read" else source).read_bytes()
                    with log.open("x") as handle:
                        subprocess.run(["taskset", "-c", "2", binaries[engine], "-script", script],
                                       cwd=output, stdout=handle, stderr=subprocess.STDOUT, env=settings,
                                       check=True, timeout=900)
                    content = log.read_text(errors="replace")
                    if single and content.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
                        raise ValueError(f"DuckDB thread check failed: {label}")
                    if "SpecialNet: preserving insertion order with Lookup" in content:
                        raise ValueError(f"Unexpected fallback: {label}")
                    metrics = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$", content, re.M)
                    expected = ["native_def_read", "native_def_write"] if phase == "native" else ["edadb_" + phase]
                    if [metric for metric, _ in metrics] != expected:
                        raise ValueError(f"Missing timings: {label}")
                    checksum = ""
                    if phase != "write":
                        if export.read_bytes() != reference.read_bytes():
                            raise ValueError(f"DEF mismatch: {label}")
                        checksum = digest(export)
                    elif route == "sqlite" or route == "sqlite_before":
                        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
                            ddl = [row[0] for row in connection.execute("SELECT sql FROM sqlite_schema WHERE "
                                   "type='index' AND name LIKE '%__edadb_parent_fk_idx' ORDER BY name")]
                        if len(ddl) != (13 if route == "sqlite" else 0):
                            raise ValueError(f"Unexpected parent indexes: {label}")
                        if route == "sqlite":
                            index_ddl = ddl
                    elif route.endswith("_default"):
                        threads = int(duck_query(database, "SELECT current_setting('threads')"))
                        if threads != manifest.setdefault("default_duckdb_threads", threads):
                            raise ValueError("DuckDB default changed between rounds")
                    for metric, elapsed in metrics:
                        writer.writerow((number, route, metric, mode, elapsed, checksum))
                    print(label, metrics, flush=True)
    manifest.update(status="PASS", canonical_sha256=digest(reference), parent_index_ddl=index_ddl,
                    samples_sha256=digest(output / "samples.tsv"), duck_sql_sha256=digest(duck_sql))
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
