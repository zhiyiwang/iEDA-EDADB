"""Audit complete rounds and publish compact evidence, not databases or build products."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import statistics
import subprocess

from commands import BASE, ROOT, sha


def records(path):
    with path.open() as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("full", "layers", "graph", "sync", "tools", "output"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    baseline = json.loads(BASE.read_text())
    commands = records(args.full / "commands.tsv")
    layers = records(args.layers / "layers.tsv")
    graph = records(args.graph / "graph.tsv")
    if [row["engine"] for row in graph] != ["native", "sqlite", "duckdb"] or any(
        row["export_sha256"] != baseline["canonical_sha256"] or row["graph_sha256"] != graph[0]["graph_sha256"]
        or int(row["graph_records"]) <= 0 for row in graph
    ):
        raise ValueError("Incomplete object-graph validation")
    if len(commands) != 70 or any(row["export_sha256"] != baseline["canonical_sha256"] for row in commands
            if row["phase"] in ("native_def_read", "native_def_write", "edadb_read", "adapter.root.Net")):
        raise ValueError("Incomplete command validation")
    groups = {}
    for row in commands + layers:
        kind = row.get("case") or row["pass"]
        key = (row["engine"], kind, row["phase"])
        values = groups.setdefault(key, {})
        number = int(row["round"])
        if number in values or float(row["ms"]) < 0:
            raise ValueError(key)
        values[number] = float(row["ms"])
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with (out / "statistics.tsv").open("x") as handle:
        print("engine\tcase\tphase\tn\tmedian_ms\tmin_ms\tmax_ms", file=handle)
        for key, values in sorted(groups.items()):
            if key[1] == "stages" and key[2] not in ("edadb_read", "adapter.root.Net"):
                if set(values) != {0}:
                    raise ValueError(key)
                continue
            if set(values) != set(range(6)):
                raise ValueError(key)
            formal = [values[index] for index in range(1, 6)]
            print(*key, len(formal), round(statistics.median(formal), 6), min(formal), max(formal), sep="\t", file=handle)
    for path in [args.full / "commands.tsv", *(args.layers / name for name in
                 ("layers.tsv", "audit.json", "sqlite.tsv", "duckdb.tsv", "plans.tsv")), args.graph / "graph.tsv"]:
        shutil.copyfile(path, out / path.name)
    with (out / "write-detail.tsv").open("x") as handle:
        print("engine\tlevel\tphase\tms", file=handle)
        for engine in ("sqlite", "duckdb"):
            log = (args.full / f"0-{engine}-write-stages.log").read_text()
            for level, key, ns in re.findall(r"^EDADB_(STAGE|DETAIL)\twrite\t([^\t]+)\tns\t(\d+)(?:\t1)?$", log, re.M):
                print(engine, level, key, int(ns) / 1e6, sep="\t", file=handle)
    with (out / "read-detail.tsv").open("x") as handle:
        print("round\tengine\tlevel\tphase\tms", file=handle)
        for number in range(6):
            for engine in ("sqlite", "duckdb"):
                log = (args.full / f"{number}-{engine}-read-stages.log").read_text()
                for level, key, ns in re.findall(r"^EDADB_(STAGE|DETAIL)\tread\t([^\t]+)\tns\t(\d+)(?:\t1)?$", log, re.M):
                    print(number, engine, level, key, int(ns) / 1e6, sep="\t", file=handle)
    trace_counts = {}
    for engine in ("native", "sqlite", "duckdb"):
        name = "0-" + engine + ("-native-sync" if engine == "native" else "-write-sync")
        trace = args.sync / (name + ".trace")
        lines = trace.read_text().splitlines()
        trace_counts[engine] = {call: sum(call + "(" in line and line.endswith("= 0") for line in lines)
                                for call in ("fsync", "fdatasync")}
        if not any(row["engine"] == engine for row in records(args.sync / "commands.tsv")):
            raise ValueError("Incomplete syscall trace")
        shutil.copyfile(trace, out / (engine + "-sync.txt"))
    probes = ["probe-sqlite", "probe-duckdb", "net-sqlite", "net-duckdb", "trace-sqlite.so", "trace-duckdb.so", "duck-sql"]
    here = Path(__file__).resolve().parent
    with sqlite3.connect((args.full.resolve() / "0-sqlite.db").as_uri() + "?mode=ro", uri=True) as database:
        tables = [row[0] for row in database.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
        sqlite_schema = dict(tables=len(tables), primary_keys=sum(any(col[5] for col in database.execute(
            f'PRAGMA table_info("{name}")')) for name in tables), foreign_keys=sum(len({col[0] for col in
            database.execute(f'PRAGMA foreign_key_list("{name}")')}) for name in tables),
            explicit_indexes=database.execute("SELECT count(*) FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL").fetchone()[0],
            journal_mode=database.execute("PRAGMA journal_mode").fetchone()[0])
    def duck_scalar(sql):
        return subprocess.check_output([args.tools / "duck-sql", args.full / "0-duckdb.db", sql], text=True).strip()
    duck_schema = dict(tables=int(duck_scalar("SELECT count(*) FROM duckdb_tables() WHERE NOT internal")),
                       primary_keys=int(duck_scalar("SELECT count(*) FROM duckdb_constraints() WHERE constraint_type='PRIMARY KEY'")),
                       foreign_keys=int(duck_scalar("SELECT count(*) FROM duckdb_constraints() WHERE constraint_type='FOREIGN KEY'")),
                       explicit_indexes=int(duck_scalar("SELECT count(*) FROM duckdb_indexes()")), version=duck_scalar("SELECT version()"))
    settings = ROOT / "scripts/design/sky130_gcd/script/DB_script/db_path_setting.tcl"
    lefs = subprocess.check_output(["tclsh"], input=f"source {{{settings}}}\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {{puts $f}}\n",
            text=True, env=dict(os.environ, FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"), SDC_FILE="/dev/null")).splitlines()
    manifest = dict(host=socket.gethostname(), cpu=2, warmup=1, formal=5, sync_calls=trace_counts,
                    catalog=dict(sqlite=sqlite_schema, duckdb=duck_schema), lefs_sha256={name: sha(name) for name in lefs},
                    milestone_parent=subprocess.check_output(["git", "-C", ROOT, "rev-parse",
                        "milestone/ieda-edadb-ordered-scan-v1^{commit}"], text=True).strip(),
                    core=subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD:src/database/edadb/core"], text=True).strip(),
                    milestone_manifest_sha256=sha(BASE), input_sha256=baseline["input_sha256"],
                    benchmark_sha256=baseline["benchmark_sha256"], canonical_sha256=baseline["canonical_sha256"],
                    binaries={key: baseline["binaries"][key] for key in ("native", "sqlite", "duckdb")},
                    probe_sha256={name: sha(args.tools / name) for name in probes},
                    script_sha256={path.name: sha(path) for path in here.iterdir() if path.is_file()},
                    artifacts_sha256={path.name: sha(path) for path in out.iterdir()},
                    work=str(args.full.resolve().parent))
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
