"""Paired two-family timing on accepted, real all-nested snapshots; no production switches changed."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess

HERE = Path(__file__).resolve().parent
TEST = HERE.parents[1]
ROOT = TEST.parents[3]
DESIGN = ROOT / "scripts/design/sky130_gcd"
FAMILIES = ("Instance", "Net")
MODES = ("columns", "shadow", "idb_read", "chunk_write", "idb_write")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def graph_trace(log):
    return [line for line in log.splitlines() if line.startswith(("BACKLINK\t", "VIRTUAL\t"))]


def main():
    parser = argparse.ArgumentParser()
    for name in ("freeze", "tools", "work", "out"):
        parser.add_argument("--" + name, required=True, type=lambda path: Path(path).resolve())
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--cpu", type=int, default=2)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("at least one measured round")
    cpu = str(args.cpu)
    lock = open("/tmp/all-nested-snapshot.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    args.work.mkdir(parents=True, exist_ok=False)
    args.out.mkdir(parents=True, exist_ok=False)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("EDADB_", "IEDA_", "NI_", "PATHS_", "LD_PRELOAD"))}
    env.update(DESIGN_TCL_SCRIPT_DIR=str(DESIGN / "script"), FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"),
               SDC_FILE="/dev/null", EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")
    lefs = subprocess.check_output(["tclsh"], env=env, text=True, input=(
        'source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\n'
        'puts $TECH_LEF_PATH\nforeach path $LEF_PATH {puts $path}\n')).splitlines()
    bins = {name: args.tools / name for name in ("families", "chunks")}
    bins.update(graph=args.freeze/"full-duckdb/bin/graph", product=args.freeze/"full-duckdb/bin/iEDA",
                sql=args.freeze/"duck-sql", flush=args.freeze/"flush-fault.so")
    samples = []
    receipt = dict(host=socket.gethostname(), cpu=args.cpu, threads=1, warmups=1, rounds=args.rounds,
                   commits={key: subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip()
                            for key, path in (("ieda", ROOT), ("core", ROOT/"src/database/edadb/core"))},
                   binaries={name: sha(path) for name, path in bins.items()},
                   probes={path.name: sha(path) for path in (HERE/"families.cpp", HERE/"chunks.cpp", HERE/"run.py")},
                   lefs={Path(path).name: sha(Path(path)) for path in lefs}, designs={})
    for design, filename in (("filler", "iPL_filler_result.def"), ("routed_irt", "iRT_result.def")):
        folder = args.work / design
        folder.mkdir()
        seed_dir = args.freeze / "duckdb-roundtrip" / design
        database = seed_dir / "design.db"
        source = DESIGN / "result" / filename
        def_hash = sha(seed_dir / "native.def")
        expected = graph_trace((seed_dir / "native.log").read_text())
        if not expected:
            raise ValueError("missing native graph oracle")

        def execute(label, cmd, **extra):
            log = folder / (label + ".log")
            with log.open("x") as stream:
                subprocess.run(["taskset", "-c", cpu, *cmd], cwd=folder, env=dict(env, **extra),
                               stdout=stream, stderr=subprocess.STDOUT, timeout=240, check=True)
            return log.read_text()

        def scalar(sql):
            return subprocess.check_output([bins["sql"], database, sql], text=True).strip()

        def verify(target):
            attach = "ATTACH '" + str(target).replace("'", "''") + "' AS proof (READ_ONLY); "
            checks = []
            for table in ("iInstSD", "iNetSD"):
                original, output = f"SELECT * FROM main.{table}", f"SELECT * FROM proof.main.{table}"
                checks.extend((f"({original} EXCEPT ALL {output})", f"({output} EXCEPT ALL {original})"))
            catalog = "SELECT table_name,sql FROM duckdb_tables() WHERE database_name="
            for left, right in (("current_database()", "'proof'"), ("'proof'", "current_database()")):
                checks.append(f"({catalog}{left} EXCEPT ALL {catalog}{right})")
            diff = " + ".join("(SELECT count(*) FROM " + check + ")" for check in checks)
            if scalar(attach + "SELECT " + diff) != "0":
                raise ValueError(f"full rows or DDL differ: {target}")

        schedule = folder / "flush.tsv"
        initial = folder / "diagnostic.db"
        diagnostic = execute("schedule", [bins["families"], "write", source, initial, *lefs],
                             LD_PRELOAD=str(bins["flush"]))
        flushes = [line.split("\t")[1:] for line in diagnostic.splitlines()
                   if line.startswith(("NI_FLUSH\tiInstSD\t", "NI_FLUSH\tiNetSD\t"))]
        schedule.write_text("".join("\t".join(parts) + "\n" for parts in flushes))
        verify(initial)
        totals = {table: int(scalar("SELECT count(*) FROM " + table)) for table in ("iInstSD", "iNetSD")}
        if not all(sum(int(count) for name, count in flushes if name == table) == total > 0
                   for table, total in totals.items()):
            raise ValueError("flush schedule coverage")
        oracle = dict(seed_sha256=sha(database), input_sha256=sha(source), native_def_sha256=def_hash,
                      graph_records=len(expected), rows=totals, flushes=flushes, checked_runs=0)
        receipt["designs"][design] = oracle
        for iteration in range(args.rounds + 1):
            shift = (iteration + (design == "routed_irt")) % len(MODES)
            modes = MODES[shift:] + MODES[:shift]
            for mode in modes:
                label = f"{iteration}-{mode}"
                output = folder / (label + (".def" if mode == "idb_read" else ".db"))
                if mode == "idb_read":
                    log = execute(label, [bins["graph"], database, source, output, *lefs], EDADB_STAGE_TIMING="1")
                    if ("GRAPH PASS" not in log.splitlines() or sha(output) != def_hash or graph_trace(log) != expected):
                        raise ValueError("native DEF or graph mismatch")
                    values = [(p[2].split(".")[-1], int(p[4]) / 1e6) for p in map(lambda s: s.split("\t"), log.splitlines())
                              if len(p) == 6 and p[:2] == ["EDADB_DETAIL", "read"] and p[3] == "ns"
                              and p[5] == "1" and p[2] in ("adapter.root.Net", "adapter.root.Instance")]
                else:
                    if mode in ("columns", "chunk_write"):
                        cmd = [bins["chunks"], "columns" if mode == "columns" else "write", database, output, schedule]
                    else:
                        cmd = ([bins["families"], "shadow", database, output] if mode == "shadow" else
                               [bins["families"], "write", source, output, *lefs])
                    log = execute(label, cmd)
                    verify(output)
                    values = [(p[2], float(p[3])) for p in (line.split("\t") for line in log.splitlines())
                              if len(p) == 4 and p[:2] == ["REF", mode]]
                if sorted(name for name, _ in values) != sorted(FAMILIES) or not all(ms > 0 for _, ms in values):
                    raise ValueError("incomplete timing: " + label)
                for family, ms in values:
                    samples.append((design, iteration, modes.index(mode), mode, family, f"{ms:.6f}"))
                oracle["checked_runs"] += 1
            print(f"{design}: round {iteration}/{args.rounds} verified", flush=True)
    with (args.out / "samples.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("design", "round", "order", "mode", "family", "ms"))
        writer.writerows(samples)
    (args.out / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
