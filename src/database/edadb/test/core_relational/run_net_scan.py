"""Isolate query order, client extraction and FK consumption on test10 Segment and Point."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "results/relational-read/p15-p16"
TABLES = {"segment": (4, 10, 468703, 30315719), "point": (7, 3, 679431, 43966661)}
CASES = [("ordered", "all"), ("scan", "cursor"), ("ordered", "cursor"), ("scan", "all")]
SAMPLE_ONLY = [("ordered", "skip_name"), ("ordered", "skip_fk"), ("integer", "all")]


def queries(engine, table):
    line, local, _, _ = TABLES[table]
    ordered = (SOURCE / (engine + ".sql")).read_text().splitlines()[line].removesuffix(";")
    select, order = ordered.split(" ORDER BY ")
    name = '"iNetSD__net_name_sd"'
    if select.split(" FROM ")[0][7:].split(", ")[local] != name or not order.startswith(name + " COLLATE "):
        raise ValueError("unexpected Net key projection or ordering")
    return {"ordered": ordered, "scan": select, "integer": select + " ORDER BY " + order.split(", ", 1)[1]}


def plan(program, engine, database, table, sql):
    if engine == "sqlite":
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
            steps = [row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + sql)]
            seeks = sum(row[1] == "DeferredSeek" for row in connection.execute("EXPLAIN " + sql))
        return "; ".join(steps) + f"; DeferredSeek ops={seeks}"
    tree = json.loads(subprocess.check_output([program, engine, database, table, "plan"], input=sql, text=True))
    steps = []
    while tree:
        node, = tree
        steps.append(node["name"].strip())
        tree = node["children"]
    return " > ".join(steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("scale", choices=["sample", "full"])
    parser.add_argument("sqlite", type=Path)
    parser.add_argument("duckdb", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sample = args.scale == "sample"
    cases = CASES + (SAMPLE_ONLY if sample else [])
    checked = {}
    program_hash = hashlib.sha256(args.program.read_bytes()).hexdigest()
    with args.output.open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow("scale engine table round order client seconds cpu_s rows payload bag sequence sorts plan binary_sha256".split())
        for engine in ("sqlite", "duckdb"):
            plans = {}
            database = getattr(args, engine).resolve(strict=True)
            for table in TABLES:
                statements = queries(engine, table)
                expected = TABLES[table][2 if sample else 3]
                for iteration in (range(6) if sample else [1]):
                    ordered = cases[iteration:] + cases[:iteration] if sample else cases
                    for order, mode in (ordered if iteration % 2 else reversed(ordered)):
                        sql = statements[order]
                        if sql not in plans:
                            plans[sql] = plan(args.program, engine, database, table, sql)
                        print(time.strftime("%T"), engine, table, iteration, order, mode, flush=True)
                        command = [args.program, engine, database, table, mode]
                        record = subprocess.check_output(command, input=sql, text=True).strip().split("\t")
                        elapsed, cpu, rows, payload, bag, sequence, sorts = record
                        if int(rows) != expected or not float(elapsed) > 0 or not float(cpu) > 0:
                            raise ValueError(record)
                        if mode != "cursor":
                            for key, value in [((table, "payload"), payload), ((table, mode), bag)]:
                                if checked.setdefault(key, value) != value:
                                    raise ValueError((key, checked[key], value))
                        writer.writerow([args.scale, engine, table, iteration, order, mode, *record, plans[sql], program_hash])
                        stream.flush()


if __name__ == "__main__":
    main()
