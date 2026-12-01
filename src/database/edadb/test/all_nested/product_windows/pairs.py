"""Full product comparisons. Parallel LEF setup, one pinned process at a time inside timed windows."""
import argparse
import csv
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[5]
DESIGN = ROOT/"scripts/design/sky130_gcd"
sys.path.insert(0, str(HERE.parent))
import bench_barrier


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def environment():
    clean = {key: val for key, val in os.environ.items()
             if not key.startswith(("EDADB_", "IEDA_", "PW_", "NI_", "BENCH_", "LD_PRELOAD"))}
    return dict(clean, DESIGN_TCL_SCRIPT_DIR=str(DESIGN/"script"), FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"),
                SDC_FILE="/dev/null", EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered",
                EDADB_STAGE_TIMING="1", BENCH_CHECKPOINT_MIB="1")


def sql(cli, db, query):
    return subprocess.check_output([cli, db, query], text=True).strip()


def equal_db(cli, source, candidate, tables):
    if not candidate.is_file():
        raise ValueError(f"missing {candidate}")
    checks = []
    for table in tables:
        for first, second in (("main", "proof.main"), ("proof.main", "main")):
            checks.append(f'(SELECT count(*) FROM (SELECT * FROM {first}."{table}" EXCEPT ALL SELECT * FROM {second}."{table}"))')
    for first, second in (("current_database()", "'proof'"), ("'proof'", "current_database()")):
        catalog = "SELECT table_name, sql FROM duckdb_tables() WHERE database_name="
        checks.append(f"(SELECT count(*) FROM ({catalog}{first} EXCEPT ALL {catalog}{second}))")
    attach = "ATTACH '" + str(candidate).replace("'", "''") + "' AS proof (READ_ONLY); "
    if sql(cli, source, attach + "SELECT " + "+".join(checks)) != "0":
        raise ValueError(f"row or catalog mismatch: {candidate}")


def metric(log, prefix, name):
    hits = [line.split("\t") for line in log.splitlines() if line.startswith(prefix + "\t")]
    value, = [int(row[4]) for row in hits if row[2:4] == [name, "ns"]]
    return value / 1e6


def main():
    parser = argparse.ArgumentParser()
    for name in ("freeze", "work", "out"):
        parser.add_argument("--"+name, required=True, type=lambda arg: Path(arg).resolve())
    parser.add_argument("--rounds", type=int, default=6)
    args = parser.parse_args()
    out, work, freeze = args.out, args.work, args.freeze
    out.mkdir(parents=True, exist_ok=False)
    lock = open("/tmp/all-nested-snapshot.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    env = environment()
    env["LD_PRELOAD"] = str(work/"checkpoint.so")
    driver = out/"driver.tcl"
    original = (ROOT/"scripts/edadb/performance/benchmark.tcl").read_text()
    gate = '    set ready [open /dev/fd/$::env(PAIRS_READY_FD) w]\n    puts -nonewline $ready R\n    close $ready\n    if {[gets stdin] ne "GO"} {error "missing GO"}\n'
    for mode in ("read", "write"):
        needle = "    time_command edadb_" + mode
        if original.count(needle) != 1:
            raise ValueError(needle)
        original = original.replace(needle, gate + needle)
    driver.write_text(original)
    product = freeze/"full-duckdb/bin/iEDA"
    trial = work/"trial/iEDA"
    release = work/"release/iEDA"
    cli = freeze/"duck-sql"
    cases = {"filler": "iPL_filler_result.def", "routed_irt": "iRT_result.def"}
    arms = {"W0": (trial, {}), "WI": (trial, {"PW_INSTANCE":"1"}), "WIN": (trial, {"PW_INSTANCE":"1","PW_NET":"1"}),
            "Wold": (product, {}), "Wnew": (release, {}), "R0": (trial, {}), "RC": (trial, {"PW_CACHE":"1"})}
    cpus, _ = bench_barrier.allocate(2, len(arms))
    manifest = dict(cpu=2, warmup=1, rounds=args.rounds, checkpoint_mib=1, threads=1,
                    builds={key: sha(binary) for key,binary in (("trial",trial),("release",release),("milestone",product))},
                    files={name:sha(HERE/name) for name in ("net_clock.h","pairs.py","build.py")},
                    snapshots={}, driver_sha256=sha(driver), verified_outputs=0)
    with (out/"samples.tsv").open("x") as sink, (out/"net.tsv").open("x") as nsink:
        writer = csv.writer(sink, delimiter="\t", lineterminator="\n")
        writer.writerow("design round arm position rw_ms instance_ms net_ms commit_ms command_ms rss_kib".split())
        clocks = csv.writer(nsink, delimiter="\t", lineterminator="\n")
        clocks.writerow("design round slot calls ns".split())
        for block in range(args.rounds + 1):
            for case, filename in cases.items():
                source = DESIGN/"result"/filename
                seed = freeze/"duckdb-roundtrip"/case/"design.db"
                oracle = sha(seed.with_name("native.def"))
                tables = sql(cli, seed, "SELECT table_name FROM duckdb_tables() WHERE NOT internal").splitlines()
                if len(tables) != 15:
                    raise ValueError(tables)
                manifest["snapshots"][case] = dict(def_sha=sha(source), db_sha=sha(seed), oracle=oracle)
                order = list(arms)
                shift = (block // 2 + (case == "routed_irt")) % len(order)
                order = order[shift:] + order[:shift]
                if block % 2 == (case == "filler"):
                    order.reverse()
                folders, jobs = [], []
                for idx, arm in enumerate(order):
                    mode = "read" if arm.startswith("R") else "write"
                    folder = out/f"{block}-{case}-{arm}"
                    folder.mkdir()
                    folders.append(folder)
                    binary, switches = arms[arm]
                    jobs.append((folder, cpus[idx], dict(env, **switches, PRODUCT=str(binary), DRIVER=str(driver),
                        INPUT_DEF=str(source), PERF_MODE=mode, EDADB_DB_PATH=str(seed if mode=="read" else folder/"design.db"),
                        OUTPUT_DEF=str(folder/"export.def"))))
                observations = bench_barrier.wave(["sh","-c",'exec "$PRODUCT" -script "$DRIVER"'], jobs, "command", 2)
                for idx,(arm, folder, obs) in enumerate(zip(order, folders, observations)):
                    mode = "read" if arm.startswith("R") else "write"
                    log = (folder/"command.log").read_text()
                    if log.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1 or "BENCH_CHECKPOINT\t1.0 MiB" not in log:
                        raise ValueError(f"configuration: {folder}")
                    commit = 0
                    if mode == "write":
                        if [s for s in log.splitlines() if s.startswith("BENCH_TXN")] != ["BENCH_TXN\tBEGIN TRANSACTION;", "BENCH_TXN\tCOMMIT;"]:
                            raise ValueError(f"transaction: {folder}")
                        commit = metric(log, "EDADB_DETAIL", "adapter.transaction.commit")
                        equal_db(cli, seed, folder/"design.db", tables)
                    elif sha(folder/"export.def") != oracle:
                        raise ValueError(f"DEF: {folder}")
                    command, = [int(row.split("\t")[2])/1000 for row in log.splitlines() if row.startswith("EDADB_PERF\t")]
                    times = [metric(log,"EDADB_STAGE",mode)-commit, metric(log,"EDADB_DETAIL","adapter.root.Instance"),
                             metric(log,"EDADB_DETAIL","adapter.root.Net"), commit, command]
                    writer.writerow([case, block, arm, idx, *(f"{value:.6f}" for value in times), obs["peak_rss_kib"]])
                    manifest["verified_outputs"] += 1
                sink.flush()
                print(f"{case} round {block}/{args.rounds} verified", flush=True)
        for case,filename in cases.items():
            seed = freeze/"duckdb-roundtrip"/case/"design.db"
            for repeat in range(4):
                folder = out/f"diag-{case}-{repeat}"
                folder.mkdir()
                runenv = dict(env, PW_NET_CLOCK="1", PB_MODE="read", EDADB_DB_PATH=str(seed),
                              INPUT_DEF=str(DESIGN/"result"/filename), OUTPUT_DEF=str(folder/"export.def"))
                log = subprocess.check_output(["taskset","-c","2",trial,"-script",HERE.parents[1]/"pin_batch/check.tcl"],
                    text=True, cwd=folder, env=runenv, stderr=subprocess.STDOUT)
                (folder/"read.log").write_text(log)
                rows = [line.split("\t")[1:] for line in log.splitlines() if line.startswith("NET_CLOCK\t")]
                if len(rows)!=6 or not all(int(n)==677 and int(ns)>0 for _,n,ns in rows) or sha(folder/"export.def")!=manifest["snapshots"][case]["oracle"]:
                    raise ValueError(f"incomplete Net diagnostic: {folder}")
                for row in rows:
                    clocks.writerow([case,repeat,*row])
                clocks.writerow([case,repeat,"family",1,round(metric(log,"EDADB_DETAIL","adapter.root.Net")*1e6)])
            print(f"{case} Net diagnosis verified",flush=True)
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")


if __name__ == "__main__":
    main()
