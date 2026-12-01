"""Separate product runs; attribute table CPU without putting per-column timers in the replay A/B."""
import csv
import fcntl
import os
import sys
from pathlib import Path

from run import ARGS, bench_barrier, environment, equal_db, inputs, sql


def probe(folder,base,prior,freeze):
    lock=open("/tmp/all-nested-snapshot.lock","a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cli=freeze/"duck-sql"
    cases=inputs(prior)
    tables=sql(cli,freeze/"duckdb-roundtrip/filler/design.db","SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()
    cpus,coordinator=bench_barrier.allocate(2,len(cases))
    os.sched_setaffinity(0,{coordinator})
    with (folder/"columns.tsv").open("x") as sink:
        writer=csv.writer(sink,delimiter="\t",lineterminator="\n")
        writer.writerow("round case table table_cpu_ns write_calls write_cpu_ns analyze_calls analyze_cpu_ns compress_calls compress_cpu_ns other_calls other_cpu_ns".split())
        for block in range(4):
            order=ARGS[block%3:]+ARGS[:block%3]
            jobs=[]
            for index,case in enumerate(order):
                job=folder/f"columns-{block}-{case}"; job.mkdir()
                jobs.append((job,cpus[index],dict(environment(),INPUT_DEF=str(cases[case]),PERF_MODE="write",
                    EDADB_DB_PATH=str(job/"design.db"),DRIVER=str(prior/"formal/driver.tcl"),APP=str(base/"release/iEDA"),
                    LD_PRELOAD=f"{folder}/columns.so:{folder}/trace.so:{base}/checkpoint.so")))
            bench_barrier.wave(["sh","-c",'exec "$APP" -script "$DRIVER"'],jobs,"command",2)
            for case,(job,_,_) in zip(order,jobs):
                log=(job/"command.log").read_text()
                assert log.count("BENCH_TXN\tCOMMIT;")==1 and log.count("BENCH_CHECKPOINT\t1.0 MiB")==1
                lines=[s.split("\t")[1:] for s in log.splitlines() if s.startswith("CR_TABLE\t")]
                assert sorted(r[0] for r in lines)==tables
                for row in lines:
                    total,calls_write,write,n_analyze,analyze,n_compress,compress,n_other,other=map(int,row[1:])
                    assert total>=write>=analyze+compress+other>=0
                    writer.writerow([block,case,*row])
                equal_db(cli,folder/("capture-"+case)/"seed.db",job/"design.db",tables)
            sink.flush(); print("columns",block,"verified",flush=True)


if __name__=="__main__":
    probe(*(Path(p).resolve() for p in sys.argv[1:]))
