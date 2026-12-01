"""Paired engine-only references, complete commands, and independent round-trip audit."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import sqlite3
import statistics
import subprocess
import time

from commands import BASE, PERF, ROOT, sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("setup", "bench", "audit"))
    for key in ("work", "seed", "trace_tools"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    work, seed, trace_tools = (item.resolve() for item in (args.work, args.seed, args.trace_tools))
    milestone = json.loads(BASE.read_text())
    bins = {engine: Path(milestone["binaries"][engine]["path"]) for engine in ("native", "sqlite", "duckdb")}
    bins["candidate"] = work / "candidate/iEDA"
    workspace = ROOT / "scripts/design/sky130_gcd"
    source = workspace / "result/iPL_filler_result.def"
    tcl = PERF / "benchmark.tcl"
    env = dict(os.environ, WORKSPACE=str(workspace), CONFIG_DIR=str(workspace / "iEDA_config"),
               FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"), TCL_SCRIPT_DIR=str(workspace / "script"),
               INPUT_DEF=str(source), NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null",
               EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered", EDADB_STAGE_TIMING="0")
    env.pop("LD_PRELOAD", None)
    engines = ("sqlite", "duckdb")
    def command(engine, mode, database, name, trace=False):
        log = work / (name + ".log")
        export = work / (name + ".def")
        settings = dict(env, PERF_MODE=mode, EDADB_DB_PATH=str(database), OUTPUT_DEF=str(export))
        if trace:
            settings["LD_PRELOAD"] = str(trace_tools / f"trace-{engine}.so")
        (database if mode == "read" else source).read_bytes()
        if mode == "write" and database.exists():
            raise FileExistsError(database)
        with log.open("x") as out:
            subprocess.run(["taskset", "-c", "2", bins[engine], "-script", tcl], cwd=work, env=settings,
                           stdout=out, stderr=subprocess.STDOUT, check=True, timeout=600)
        content = log.read_text(errors="replace")
        if mode != "write" and sha(export) != milestone["canonical_sha256"]:
            raise ValueError("DEF differs from native: " + name)
        if engine == "duckdb" and content.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
            raise ValueError("thread setting: " + name)
        metrics = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$", content, re.M)
        keys = ["native_def_read", "native_def_write"] if mode == "native" else ["edadb_" + mode]
        if [key for key, us in metrics] != keys:
            raise ValueError(name)
        return [(key, int(us) / 1000) for key, us in metrics]

    def engine_call(engine, mode, dest):
        database = seed / f"5-{engine}.db"
        if mode == "read":
            database = dest
            database.read_bytes()
            dest = work / (engine + ".sql")
        cmd = ["taskset", "-c", "2", work / "engine", engine, mode, database, dest]
        return subprocess.check_output(cmd, text=True, cwd=work, timeout=300).strip().split("\t")

    if args.phase == "setup":
        for key in ("native", *engines):
            if sha(bins[key]) != milestone["binaries"][key]["sha256"]:
                raise ValueError(key)
        if sha(source) != milestone["input_sha256"] or sha(tcl) != milestone["benchmark_sha256"]:
            raise ValueError("not the milestone input/driver")
        for engine in engines:
            command(engine, "read", seed / f"5-{engine}.db", "trace-" + engine, True)
            content = (work / ("trace-" + engine + ".log")).read_text()
            queries = re.findall(r'^PATH_SQL\t(SELECT [^\n]* FROM "i[A-Za-z][^"]*"[^\n]*)$', content, re.M)
            if not queries:
                raise ValueError("no adapter SQL")
            (work / (engine + ".sql")).write_text("\n".join(queries) + "\n")
        return
    if args.phase == "bench":
        with (work / "samples.tsv").open("x", buffering=1) as out:
            print("round\troute\tphase\tms\tschema_ms\tdata_ms\tclose_ms\trows_cells_digest", file=out)
            cases = ["native", "sqlite", "duckdb", "key_pair", "sqlite:read", "sqlite:single",
                     "sqlite:multi", "duckdb:read", "duckdb:append", "duck_read"]
            expected = None
            for number in range(6):
                start = time.monotonic()
                for case in cases[number:] + cases[:number]:
                    name = f"{number}-{case.replace(':','-')}"
                    if ":" in case:
                        engine, mode = case.split(":")
                        dest = (seed / f"5-{engine}.db") if mode == "read" else work / (name + ".db")
                        tag, elapsed, *extra = engine_call(engine, mode, dest)
                        if mode == "read":
                            if expected is None: expected = extra
                            if tag != "READ" or extra != expected: raise ValueError((case, extra, expected))
                            row = [number, case, "read", elapsed, "", "", "", ",".join(extra)]
                        else:
                            if tag != "WRITE" or len(extra) != 3: raise ValueError(case)
                            row = [number, case, "write", elapsed, *extra, ""]
                        print(*row, sep="\t", file=out)
                    else:
                        keys = (["sqlite", "candidate"] if number % 2 == 0 else ["candidate", "sqlite"]) if case == "key_pair" else [case]
                        for key in keys:
                            if case in ("key_pair", "duck_read"):
                                engine = "duckdb" if case == "duck_read" else key
                                result = command(engine, "read", seed / ("5-duckdb.db" if case == "duck_read" else "5-sqlite.db"), name + "-" + key)
                            else:
                                result = command(key, "native" if case == "native" else "write", work / (name + ".db"), name)
                            for phase, elapsed in result:
                                print(number, "product:" + ("duckdb" if case == "duck_read" else key), phase, elapsed,
                                      "", "", "", "", sep="\t", file=out)
                print(f"round {number}/5 complete, {time.monotonic()-start:.0f}s; {5-number} remaining", flush=True)
        return

    def duck_sql(db, sql):
        return subprocess.check_output([trace_tools / "duck-sql", db, sql], text=True).strip()

    def scalar(db, engine, sql):
        if engine == "duckdb":
            return duck_sql(db, sql)
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
            conn.execute("ATTACH ? AS ref", (str(seed / "5-sqlite.db"),))
            return str(conn.execute(sql).fetchone()[0])

    results = []
    for engine, modes in (("sqlite", ("single", "multi")), ("duckdb", ("append",))):
        reference = seed / f"5-{engine}.db"
        with sqlite3.connect((seed / "5-sqlite.db").as_uri() + "?mode=ro", uri=True) as conn:
            names = [row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
        assert len(names) == 41
        for mode in modes:
            for number in range(6):
                db = work / f"{number}-{engine}-{mode}.db"
                if engine == "duckdb":
                    prefix = "ATTACH '" + str(reference).replace("'", "''") + "' AS ref (READ_ONLY); "
                    ddl = ("SELECT string_agg(sql,'|' ORDER BY sql) FROM (SELECT sql FROM duckdb_tables() "
                           "WHERE NOT internal UNION ALL SELECT sql FROM duckdb_indexes())")
                else:
                    prefix = ""
                    ddl = "SELECT group_concat(sql,'|') FROM (SELECT sql FROM main.sqlite_schema WHERE sql IS NOT NULL ORDER BY sql)"
                if scalar(db, engine, ddl) != scalar(reference, engine, ddl):
                    raise ValueError("DDL mismatch: " + str(db))
                checks = []
                for name in names:
                    for left, right in (("main", "ref"), ("ref", "main")):
                        checks.append(f'SELECT 1 FROM (SELECT rowid,* FROM {left}."{name}" EXCEPT SELECT rowid,* FROM {right}."{name}")')
                sql = prefix + "SELECT count(*) FROM (" + " UNION ALL ".join(checks) + ")"
                if scalar(db, engine, sql) != "0":
                    raise ValueError("Row/rowid mismatch: " + str(db))
            result = command(engine, "read", db, "restore-" + mode)
            results.append([engine, mode, "6/6", result[0][0], milestone["canonical_sha256"]])
    with (work / "audit.tsv").open("x") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["engine", "method", "ddl_and_rowid_rows", "last_reopen", "export_sha256"])
        writer.writerows(results)
    rows = list(csv.DictReader((work / "samples.tsv").open(), delimiter="\t"))
    summary = []
    for key in sorted({(row["route"], row["phase"]) for row in rows}):
        group = [row for row in rows if (row["route"], row["phase"]) == key]
        if sorted(int(row["round"]) for row in group) != list(range(6)): raise ValueError(key)
        times = [float(row["ms"]) for row in group if row["round"] != "0"]
        summary.append([*key, len(times), statistics.median(times), min(times), max(times)])
    with (work / "summary.tsv").open("x") as out:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(["route", "phase", "n", "median_ms", "min_ms", "max_ms"])
        writer.writerows(summary)
    with sqlite3.connect((seed / "5-sqlite.db").as_uri() + "?mode=ro", uri=True) as conn:
        full_projection = set()
        for sql in (work / "sqlite.sql").read_text().splitlines():
            table = re.search(r' FROM "([^"]+)"', sql)[1]
            cols = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if set(item[0] for item in conn.execute(sql).description) == cols:
                full_projection.add(table)
        lengths = {}
        persisted_rows = 0
        for name in names:
            count = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            persisted_rows += count
            if count and name not in full_projection: raise ValueError("missing row projection: " + name)
            types = {col[1]: col[2] for col in conn.execute(f'PRAGMA table_info("{name}")')}
            for field in {col[3] for col in conn.execute(f'PRAGMA foreign_key_list("{name}")') if types[col[3]] == 'TEXT'}:
                for length, freq in conn.execute(f'SELECT length(CAST("{field}" AS BLOB)),count(*) FROM "{name}" GROUP BY 1'):
                    if length is not None: lengths[length] = lengths.get(length, 0) + freq
    inputs = [work / "samples.tsv", work / "audit.tsv", *(work / (engine + ".sql") for engine in engines)]
    manifest = dict(seed_db_sha256={engine: sha(seed / f"5-{engine}.db") for engine in engines},
                    stored_rows=persisted_rows, full_projection_tables=len(full_projection), text_fk_byte_lengths=lengths,
                    cpu=2, duckdb_threads=1, warmup=1, formal_rounds=5, source_def_sha256=sha(source),
                    ieda_base="071d1e7fd", core_base="03b43ee", summary_sha256=sha(work / "summary.tsv"),
                    binaries={name: sha(path) for name, path in bins.items()}, engine=sha(work/"engine"),
                    artifacts={path.name: sha(path) for path in inputs}, canonical=milestone["canonical_sha256"],
                    source={path.name: sha(path) for path in [Path(__file__), Path(__file__).with_name("engine.cpp"),
                        ROOT / "src/database/edadb/core/include/edadb/backend/sqlite/DbStatement4Sqlite.h"]})
    (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
