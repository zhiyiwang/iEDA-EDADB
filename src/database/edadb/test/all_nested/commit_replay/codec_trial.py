"""DuckDB 1.5.6 product A/B; column probes run separately from the timings."""
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def save_rows(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(pack, driver, out, candidate, probe_only=False):
    base = pack / "src/database/edadb/test/all_nested"
    sys.path[:0] = [str(base / "commit_replay"), str(base / "product_windows"), str(base), str(pack)]
    from run import bench_barrier, environment, equal_db, records, sql, stats, sha
    from volumes import monitor
    from pomelo_baselines import ORACLE

    os.environ["LD_LIBRARY_PATH"] = str(pack / "lib")
    cli = pack / "bin/duck-sql"
    assert sql(cli, ":memory:", "SELECT version()") == "v1.5.6"
    cpus, coordinator = bench_barrier.allocate(2, 2)
    os.sched_setaffinity(0, {coordinator})
    assert candidate in ("uncompressed", "no_fsst")
    modes = ("auto", candidate)
    tables = sql(cli, pack/"ref/filler.db", "SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()
    assert len(tables) == 15
    catalog = {}
    for table in tables:
        entries = sql(cli, pack/"ref/filler.db", f"SELECT cid||':'||name FROM pragma_table_info('{table}')")
        catalog[table] = dict(line.split(":", 1) for line in entries.splitlines())
    files = [pack/"bin/iEDA", pack/"lib/libduckdb.so", out/"codec.so", out/"columns.so", out/"fields.so", driver]
    (out/"metadata.json").write_text(json.dumps(dict(files={str(path):sha(path) for path in files},
        mount=subprocess.check_output(["findmnt", "-n", "-o", "SOURCE,FSTYPE", "-T", out], text=True).strip(),
        host=os.uname().nodename, cpu=2, oracle=ORACLE), indent=2)+"\n")
    samples, fields, breakdown = [], [], []
    for block in range(7 if probe_only else 0,10):
        probe = block >= 7
        with (out/"background.jsonl").open("a") as log:
            print(json.dumps(dict(block=block, disk=monitor([out]), load=os.getloadavg())), file=log)
        for case in tuple(ORACLE)[::1 if block % 2 else -1]:
            order = modes[::1 if (block + (case == "filler")) % 2 else -1]
            folders = {mode:out/f"{block}-{case}-{mode}" for mode in order}
            for folder in folders.values():
                folder.mkdir()
            for op in ("write", "read"):
                jobs = []
                for mode, cpu in zip(order, cpus):
                    folder = folders[mode]
                    libs = [str(pack/"lib/checkpoint.so")]
                    if op == "write":
                        libs = [str(pack/"lib/trace.so"), str(out/"codec.so")]
                        if probe:
                            libs[:0] = [str(out/"fields.so"), str(out/"columns.so")]
                    else:
                        (folder/"design.db").read_bytes()
                    env = dict(environment(), PERF_MODE=op, LD_PRELOAD=":".join(libs), BENCH_FORCE_COMPRESSION=mode,
                        EDADB_STAGE_TIMING="1" if op=="write" else "0", DESIGN_TCL_SCRIPT_DIR=str(pack/"script"), FOUNDRY_DIR=str(pack/"foundry"),
                        INPUT_DEF=str(pack/f"def/{case}.def"), EDADB_DB_PATH=str(folder/"design.db"), OUTPUT_DEF=str(folder/"result.def"))
                    jobs.append((folder, cpu, env))
                bench_barrier.wave([pack/"bin/iEDA", "-script", driver], jobs, op, 2)
            for mode, folder in folders.items():
                write, read = [(folder/(op+".log")).read_text() for op in ("write", "read")]
                assert write.count("BENCH_CODEC\t"+mode+"\n") == 1 and write.count("BENCH_CHECKPOINT\t1.0 MiB\n") == 1
                assert re.findall(r"^BENCH_TXN\t(.*)$", write, re.M) == ["BEGIN TRANSACTION;", "COMMIT;"]
                db = folder/"design.db"
                assert not Path(str(db)+".wal").exists() and sha(folder/"result.def") == ORACLE[case]
                equal_db(cli, pack/f"ref/{case}.db", db, tables)
                elapsed = [int(re.search(rf"^EDADB_PERF\tedadb_{op}\t(\d+)$", log, re.M)[1])/1000
                           for op, log in (("write", write), ("read", read))]
                identity = dict(block=block, case=case, mode=mode)
                samples.append(dict(**identity, phase="probe" if probe else "formal" if block else "warmup",
                    save_ms=elapsed[0], read_ms=elapsed[1], bytes=db.stat().st_size, **stats(records(write), True)))
                if probe:
                    pending, seen = [], []
                    for line in write.splitlines():
                        parts = line.split("\t")
                        if parts[0] == "CR_FIELD":
                            pending.append(parts[1:])
                        if parts[0] != "CR_TABLE":
                            continue
                        table = parts[1]
                        seen.append(table)
                        for index, duration, *detail in pending:
                            field = dict(**identity, table=table, field=catalog[table][index], cpu_ns=int(duration))
                            if detail:
                                field.update(zip(("fsst_calls","fsst_ns"),map(int,detail),strict=True))
                            fields.append(field)
                        pending.clear()
                        keys = "table_ns write_calls write_ns analyze_calls analyze_ns compress_calls compress_ns other_calls other_ns".split()
                        breakdown.append(dict(**identity, table=table, **dict(zip(keys,map(int,parts[2:]),strict=True))))
                    assert not pending and sorted(seen)==tables and any(row["case"]==case and row["table"]=="iNetSD" and row["block"]==block and row["mode"]==mode for row in fields)
            save_rows(out/"codec-samples.tsv", samples)
            if fields:
                save_rows(out/"fields.tsv", fields)
                save_rows(out/"table-cpu.tsv", breakdown)
        print(f"block {block}: both designs, both modes verified", flush=True)


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:4]), sys.argv[4] if len(sys.argv)>4 else "uncompressed",
        sys.argv[5:]==["probe-only"])
