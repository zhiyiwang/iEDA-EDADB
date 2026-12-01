"""Replay production Net SELECTs and isolate fresh-schema costs after command timing."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess

MASK = (1 << 64) - 1
ENGINES = ("sqlite", "duckdb")


def descriptor(trace, db, output):
    queries = re.findall(r'^PATH_SQL\t(SELECT .* FROM "iNetSD[^"]*" ORDER BY .*)$', trace, re.M)
    if len(queries) != 8:
        raise ValueError(f"Expected root and seven child paths, got {len(queries)}")
    rows = cells = 0
    digest = 14695981039346656037
    tables = {}

    def mix(value):
        nonlocal digest
        digest = ((digest ^ value) * 1099511628211) & MASK

    with output.open("x") as handle:
        for query in queries:
            table = re.search(r' FROM "([^"]+)"', query)[1]
            schema = {row[1]: row[2] for row in db.execute(f'PRAGMA table_info("{table}")')}
            cursor = db.execute(query.replace('COLLATE "C"', 'COLLATE BINARY'))
            types = "".join({"TEXT": "T", "DOUBLE": "D", "BOOLEAN": "I", "TINYINT": "I",
                             "INTEGER": "I", "BIGINT": "I"}[schema[item[0]]] for item in cursor.description)
            print(types, query, sep="\t", file=handle)
            tables[table] = 0
            for row in cursor:
                tables[table] += 1
                rows += 1
                cells += len(row)
                for value, kind in zip(row, types):
                    if value is None:
                        mix(0)
                        continue
                    mix(ord(kind))
                    if kind == "T":
                        data = value.encode()
                        mix(len(data))
                        for byte in data:
                            mix(byte)
                    else:
                        mix(value if kind == "I" else struct.unpack("=Q", struct.pack("=d", value))[0])
    if len(tables) != 8:
        raise ValueError(tables)
    return (rows, cells, digest), tables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("full", type=Path, help="completed commands.py output")
    parser.add_argument("tools", type=Path, help="probe-, net-, trace- binaries for each backend, plus duck-sql")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    work, tools, full = (item.resolve() for item in (args.output, args.tools, args.full))
    work.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered", EDADB_STAGE_TIMING="0")
    env.pop("LD_PRELOAD", None)

    def run(command, **options):
        return subprocess.check_output(["taskset", "-c", "2", *command], text=True, stderr=subprocess.STDOUT,
                                       env={**env, **options}, cwd=work, timeout=180)

    def scalar(engine, database, sql):
        if engine == "duckdb":
            return run([tools / "duck-sql", database, sql]).strip()
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
            return str(connection.execute(sql).fetchone()[0])

    def schema_signature(engine, database):
        if engine == "duckdb":
            sql = ("SELECT string_agg(sql, '|' ORDER BY sql) FROM (SELECT sql FROM duckdb_tables() "
                   "WHERE NOT internal UNION ALL SELECT sql FROM duckdb_indexes())")
        else:
            sql = ("SELECT group_concat(sql,'|') FROM (SELECT sql FROM sqlite_schema WHERE "
                   "type IN ('table','index') AND sql IS NOT NULL ORDER BY sql)")
        return hashlib.sha256(scalar(engine, database, sql).encode()).hexdigest()

    expected, signatures = {}, {}
    with sqlite3.connect((full / "0-sqlite.db").as_uri() + "?mode=ro", uri=True) as reference:
        for engine in ENGINES:
            database = full / f"0-{engine}.db"
            trace = run([tools / ("net-" + engine), database, "ordered"], LD_PRELOAD=str(tools / f"trace-{engine}.so"))
            expected[engine], tables = descriptor(trace, reference, work / (engine + ".tsv"))
            signatures[engine] = schema_signature(engine, database)
    if expected["sqlite"] != expected["duckdb"]:
        raise ValueError(expected)
    with (work / "plans.tsv").open("x") as out, sqlite3.connect(
            (full / "0-sqlite.db").as_uri() + "?mode=ro", uri=True) as database:
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(["engine", "table", "plan"])
        for engine in ENGINES:
            for line in (work / (engine + ".tsv")).read_text().splitlines():
                query = line.split("\t", 1)[1]
                table = re.search(r' FROM "([^"]+)"', query)[1]
                if engine == "sqlite":
                    plan = [row[3] for row in database.execute("EXPLAIN QUERY PLAN " + query)]
                else:
                    profile = work / (table + ".json")
                    location = str(profile).replace("'", "''")
                    run([tools / "duck-sql", full / "0-duckdb.db", "SET threads=1; SET enable_profiling='json'; "
                         "SET profiling_output='" + location + "'; " + query])
                    def operators(node):
                        if "operator_name" in node:
                            yield node["operator_name"].strip()
                        for child in node["children"]:
                            yield from operators(child)
                    plan = list(operators(json.loads(profile.read_text())))
                writer.writerow([engine, table, " | ".join(plan)])
    (work / "audit.json").write_text(json.dumps(dict(rows_cells_digest=expected, table_rows=tables,
                                                      schema_sha256=signatures), indent=2) + "\n")
    with (work / "layers.tsv").open("x", buffering=1) as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["round", "engine", "case", "phase", "ms", "process_peak_kib"])
        for number in range(6):
            for engine in (ENGINES if number % 2 == 0 else ENGINES[::-1]):
                database = full / f"{number}-{engine}.db"
                for mode in (["raw", "shadow", "schema", "small"] if number % 2 == 0 else ["small", "schema", "shadow", "raw"]):
                    name = f"{number}-{engine}-{mode}"
                    rss = work / (name + ".rss")
                    fixed = mode in ("schema", "small")
                    new_db = work / (name + ".db")
                    if fixed:
                        cmd = [tools / ("probe-" + engine), mode, new_db]
                    else:
                        database.read_bytes()
                        cmd = ([tools / ("net-" + engine), database, "ordered"] if mode == "shadow" else
                               [tools / ("probe-" + engine), "raw", database, work / (engine + ".tsv")])
                    log = run(["/usr/bin/time", "-f", "%M", "-o", rss, *cmd], EDADB_STAGE_TIMING="1" if fixed else "0")
                    (work / (name + ".log")).write_text(log)
                    if engine == "duckdb" and log.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
                        raise ValueError(name)
                    if fixed:
                        if schema_signature(engine, new_db) != signatures[engine]:
                            raise ValueError("Schema differs from complete design: " + name)
                        for table in ("iNetSD", "iNetSD__wire_list_sd_iRegWireSD"):
                            if int(scalar(engine, new_db, f'SELECT count(*) FROM "{table}"')) != int(mode == "small"):
                                raise ValueError(name)
                        if mode == "small" and scalar(engine, new_db, "SELECT count(*) FROM iNetSD JOIN "
                                "iNetSD__wire_list_sd_iRegWireSD ON iNetSD__net_name_sd=_net_name_sd "
                                "WHERE _net_name_sd='probe' AND primary_key=1 AND _vec_idx=0") != "1":
                            raise ValueError(name)
                        timings = {key: int(ns)/1e6 for key, ns in re.findall(
                            r"^EDADB_(?:STAGE|DETAIL)\twrite\t([^\t]+)\tns\t(\d+)(?:\t1)?$", log, re.M)}
                        required = {"command", "init", "create", "schema.tables", "schema.commit", "schema.begin"}
                        if mode == "small":
                            required.update(("data.begin", "data.commit", "data.rows"))
                        if not required <= timings.keys():
                            raise ValueError(name)
                    elif mode == "raw":
                        ns, rows, cells, checksum = map(int, re.search(r"^RAW\t(\d+)\t(\d+)\t(\d+)\t(\d+)$", log, re.M).groups())
                        if (rows, cells, checksum) != expected[engine]:
                            raise ValueError((name, rows, cells, checksum, expected[engine]))
                        timings = {"Net": ns / 1e6}
                    else:
                        elapsed, roots, wires, segments = re.search(
                            r"^NET_READ\tordered\t([.\d]+)\t(\d+)\t(\d+)\t(\d+)$", log, re.M).groups()
                        if (roots, wires, segments) != ("677", "677", "8997"):
                            raise ValueError(name)
                        timings = {"Net": float(elapsed)}
                    for phase, elapsed in timings.items():
                        writer.writerow([number, engine, mode, phase, elapsed, int(rss.read_text())])
            print("verified round", number, flush=True)


if __name__ == "__main__":
    main()
