"""Independent syscall cross-check on a spawned product only; never used for performance timings."""
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys

from run import DRIVER, calls, environment, equal_db, inputs, records, sha, sql


def verify(folder,base,prior,freeze):
    lock=open("/tmp/all-nested-snapshot.lock","a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cli=freeze/"duck-sql"
    checked={}
    for case,source in inputs(prior).items():
        job=folder/("kernel-"+case);job.mkdir()
        db=job/"design.db"
        trace="openat,pwrite64,pwritev,pwritev2,write,writev,fsync,fdatasync,ftruncate,fallocate,mmap,msync,sync_file_range,syncfs"
        cmd=["taskset","-c","2","strace","-f","-qq","-y","-s","160","-P",str(db),"-P",str(db)+".wal",
             "-e","trace="+trace,"-o",str(job/"sys.log"),base/"release/iEDA","-script",DRIVER]
        env=dict(environment(),PERF_MODE="write",EDADB_DB_PATH=str(db),INPUT_DEF=str(source),LD_PRELOAD=str(base/"checkpoint.so"))
        with (job/"product.log").open("x") as output:
            subprocess.run(cmd,env=env,cwd=job,stdout=output,stderr=subprocess.STDOUT,timeout=240,check=True)
        ops=[]
        extra=[]
        for line in (job/"sys.log").read_text().splitlines():
            if ".wal" in line and re.search(r'= -1 ENOENT',line): continue
            if ".wal" in line: raise ValueError(line)
            hit=re.search(r'\bpwrite64\(\d+<[^>]+>, .*?, (\d+), (\d+)\)\s+= (\d+)$',line)
            if hit:
                size,offset,returned=map(int,hit.groups());assert size==returned
                ops.append(("pwrite",offset,returned));continue
            if re.search(r'\bfsync\(\d+<[^>]+>\)\s+= 0$',line):
                ops.append(("fsync",-1,0));continue
            extra.append(line)
        actual=records((folder/("capture-"+case)/"log").read_text())
        assert ops==[(r["op"],r["offset"],r["size"]) for r in calls(actual)],(case,ops)
        seed=folder/("capture-"+case)/"seed.db"
        tables=sql(cli,seed,"SELECT table_name FROM duckdb_tables() WHERE NOT internal").splitlines()
        equal_db(cli,seed,db,tables)
        checked[case]=dict(pwrites=sum(op=="pwrite" for op,_,_ in ops),fsyncs=len(ops)-sum(op=="pwrite" for op,_,_ in ops),
                           other_matching_syscalls=extra,trace_sha256=sha(job/"sys.log"))
    (folder/"kernel.json").write_text(json.dumps(checked,indent=2)+"\n")


if __name__=="__main__":
    verify(*(Path(p).resolve() for p in sys.argv[1:]))
