"""Test order-preserving access paths on throwaway copies of the test10 Net sample."""
import argparse
import csv
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

from run_net_scan import TABLES, plan, queries


def sqlite_cases(source, database):
    shutil.copyfile(source, database)
    cases = {}
    with sqlite3.connect(database) as connection:
        for table in TABLES:
            sql = queries("sqlite", table)["ordered"]
            select, order = sql.split(" ORDER BY ")
            columns, name = select[7:].split(" FROM ")
            index = connection.execute("EXPLAIN QUERY PLAN " + sql).fetchone()[3].split(" USING INDEX ")[1]
            keys = [term.split()[0] for term in order.split(", ")]
            keys.extend(column for column in columns.split(", ") if column not in keys)
            connection.execute(f'CREATE INDEX cover_{table} ON {name} ({", ".join(keys)})')
            cases[table] = {
                "original": f'{select} INDEXED BY "{index}" ORDER BY {order}',
                "cover": f'{select} INDEXED BY cover_{table} ORDER BY {order}',
            }
    return cases


def duckdb_cases(source, database, duck_sql):
    origin = str(source).replace("'", "''")
    setup = [
        "SET threads=1",
        f"ATTACH '{origin}' AS source_db (READ_ONLY)",
        'CREATE TYPE net_names AS ENUM (SELECT _net_name_sd FROM source_db.main.iNetSD ORDER BY _net_name_sd COLLATE "C")',
    ]
    cases = {}
    for table in TABLES:
        sql = queries("duckdb", table)["ordered"]
        select, order = sql.split(" ORDER BY ")
        name = select.split(" FROM ")[1]
        setup.append(f'CREATE TABLE {name} AS SELECT *, enum_code("iNetSD__net_name_sd"::net_names)::BIGINT '
                     f'AS net_rank FROM source_db.main.{name} ORDER BY rowid')
        cases[table] = {
            "original": sql,
            "rank": select + " ORDER BY net_rank ASC NULLS FIRST, " + order.split(", ", 1)[1],
        }
    setup.append('SELECT count(*) FROM (SELECT _net_name_sd AS name, '
                 'row_number() OVER (ORDER BY _net_name_sd COLLATE "C") - 1 AS expected '
                 'FROM source_db.main.iNetSD) WHERE enum_code(name::net_names) IS DISTINCT FROM expected')
    mismatch = subprocess.check_output([duck_sql, database, "; ".join(setup)], text=True)
    if mismatch.strip() != "0":
        raise ValueError("Net name ranks do not preserve the original order")
    return cases


def point_rows(engine, database, sql, duck_sql):
    if engine == "sqlite":
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
            yield from connection.execute(sql)
        return
    columns = sql[7:].split(" FROM ")[0].split(", ")
    fields = ", ".join(column + "::VARCHAR" for column in columns)
    origin = str(database).replace("'", "''")
    export = (f"SET threads=1; ATTACH '{origin}' AS sample (READ_ONLY); USE sample; "
              f"SELECT to_json([{fields}]) FROM ({sql})")
    with subprocess.Popen([duck_sql, ":memory:", export], stdout=subprocess.PIPE, text=True) as process:
        for line in process.stdout:
            index, pos_x, pos_y, name, wire, segment = json.loads(line)
            yield int(index), int(pos_x), int(pos_y), name, int(wire), int(segment)
    if process.returncode:
        raise RuntimeError("Point export failed")


def point_groups(rows):
    previous = None
    for key, group in itertools.groupby(rows, lambda row: row[3:]):
        if previous is not None and previous >= key:
            raise ValueError("Point parent groups out of order")
        previous = key
        points = list(group)
        coordinates = [None] * len(points)
        for index, pos_x, pos_y, *_ in points:
            if not 0 <= index < len(points) or coordinates[index] is not None:
                raise ValueError((key, index))
            coordinates[index] = (pos_x, pos_y)
        yield key, coordinates


def verify_points(engine, database, statements, duck_sql):
    streams = [point_groups(point_rows(engine, database, sql, duck_sql)) for sql in statements.values()]
    digest = hashlib.sha256()
    groups = points = 0
    for original, candidate in itertools.zip_longest(*streams):
        if original != candidate:
            raise ValueError("Point coordinates or parent groups differ")
        groups += 1
        points += len(original[1])
        digest.update((json.dumps(original, separators=(",", ":")) + "\n").encode("ascii"))
    if points != TABLES["point"][2]:
        raise ValueError("unexpected Point count")
    return groups, points, digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("program", "duck_sql", "sqlite", "duckdb", "directory"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    output = args.directory.resolve()
    output.mkdir()
    databases = {engine: output / (engine + ".db") for engine in ("sqlite", "duckdb")}
    experiments = {
        "sqlite": sqlite_cases(args.sqlite.resolve(strict=True), databases["sqlite"]),
        "duckdb": duckdb_cases(args.duckdb.resolve(strict=True), databases["duckdb"], args.duck_sql),
    }
    checked = {}
    with (output / "layout.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow("engine table round variant seconds cpu_s rows payload bag sequence sorts plan".split())
        for engine, tables in experiments.items():
            database = databases[engine]
            for table, statements in tables.items():
                plans = {key: plan(args.program, engine, database, table, sql) for key, sql in statements.items()}
                if engine == "sqlite" and "USING COVERING INDEX" not in plans["cover"]:
                    raise ValueError(plans)
                for iteration in range(6):
                    for variant in (statements if iteration % 2 else reversed(statements)):
                        command = [args.program, engine, database, table, "all"]
                        raw = subprocess.check_output(command, input=statements[variant], text=True)
                        row = raw.strip().split("\t")
                        if int(row[2]) != TABLES[table][2] or checked.setdefault(table, row[3:5]) != row[3:5]:
                            raise ValueError((engine, table, variant, row))
                        writer.writerow([engine, table, iteration, variant, *row, plans[variant]])
                        stream.flush()
    reference = None
    for engine, tables in experiments.items():
        result = verify_points(engine, databases[engine], tables["point"], args.duck_sql)
        if reference is not None and reference != result:
            raise ValueError("SQLite and DuckDB Point checks disagree")
        print(engine, *result)
        reference = result


if __name__ == "__main__":
    main()
