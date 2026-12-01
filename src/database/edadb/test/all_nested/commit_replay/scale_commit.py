"""Isolated writes after the four-way timing, not extra end-to-end samples."""
import os
from pathlib import Path
import sys

from scale_trial import write_rows


def probe(pack, codec, fields, work):
    base=pack/"src/database/edadb/test/all_nested"
    sys.path[:0]=[str(base),str(base/"product_windows"),str(base/"commit_replay")]
    from run import bench_barrier, environment, equal_db, sql, stats, records
    os.environ["LD_LIBRARY_PATH"]=str(pack/"lib")
    cli=pack/"bin/duck-sql"
    reference=work/"run/0-auto/design.db"
    tables=sql(cli,reference,"select table_name from duckdb_tables() where not internal order by 1").splitlines()
    assert len(tables)==15
    cpus,coord=bench_barrier.allocate(2,2)
    os.sched_setaffinity(0,{coord})
    rows=[]
    for block in range(3):
        jobs=[]
        modes=("auto","no_fsst")[::1 if block%2==0 else -1]
        for mode,cpu in zip(modes,cpus):
            folder=work/f"trace-{block}-{mode}"
            folder.mkdir()
            env=dict(environment(),PERF_MODE="write",INPUT_DEF=str(work/"gcd_x16.def"),EDADB_DB_PATH=str(folder/"design.db"),
                    TMPDIR=str(folder),DESIGN_TCL_SCRIPT_DIR=str(pack/"script"),FOUNDRY_DIR=str(pack/"foundry"),
                    BENCH_FORCE_COMPRESSION=mode,LD_PRELOAD=f"{fields}:{pack}/lib/trace.so:{codec}")
            jobs.append((folder,cpu,env))
        bench_barrier.wave([pack/"bin/iEDA","-script",pack/"driver.tcl"],jobs,"write",2)
        for mode,(folder,_,_) in zip(modes,jobs):
            log=(folder/"write.log").read_text()
            assert log.splitlines().count("BENCH_CODEC\t"+mode)==1
            columns=[line.split("\t") for line in log.splitlines() if line.startswith("CR_FIELD\t")]
            calls=sum(int(parts[3]) for parts in columns)
            score_ms=sum(int(parts[4]) for parts in columns)/1e6
            assert columns and (score_ms>0)==(calls>0)==(mode=="auto")
            events=records(log)
            costs=stats(events,True)
            writes=[row for row in events if row["op"]=="pwrite" and row["phase"]=="commit"]
            equal_db(cli,reference,folder/"design.db",tables)
            rows.append(dict(block=block,mode=mode,fsst_calls=calls,fsst_cpu_ms=score_ms,commit_pwrite_bytes=sum(row["size"] for row in writes),**costs))
        write_rows(work/"commit-probe.tsv",rows)
        print(f"commit probe {block} passed",flush=True)


if __name__=="__main__":
    probe(*(Path(arg).resolve() for arg in sys.argv[1:]))
