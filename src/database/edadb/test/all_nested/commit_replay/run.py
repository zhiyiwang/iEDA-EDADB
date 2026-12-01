"""Linux/DuckDB 1.5.6: same-volume product versus byte-exact pwrite/fsync replay."""
import csv
import fcntl
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"product_windows"))
from pairs import ROOT, DESIGN, bench_barrier, environment, equal_db, sha, sql

ARGS=("small","filler","routed_irt")
FIELDS="op phase tid flags mode offset size start end cpu".split()
DRIVER=ROOT/"scripts/edadb/performance/benchmark.tcl"


def records(text):
    return [dict(zip(FIELDS,[*fields[1:3],*map(int,fields[3:])],strict=True))
            for fields in (line.split("\t") for line in text.splitlines() if line.startswith("CR\t"))]


def calls(rows):
    return [r for r in rows if r["op"] in ("pwrite","fsync")]


def pick(rows,name):
    item,=(r for r in rows if r["op"]==name)
    return item


def shape(rows):
    return [tuple(row[k] for k in ("op","phase","flags","mode","offset","size")) for row in calls(rows)]


def raw(folder,case,style,db,recipe):
    seed=folder/("capture-"+case)
    payload=memoryview((seed/"payload.bin").read_bytes())
    reference=records(Path(recipe).read_text())
    source=calls(reference)
    transaction=pick(reference,"commit")
    jobs=[]
    cursor=0
    for item in source:
        size=item["size"]
        jobs.append((item,payload[cursor:cursor+size]))
        cursor+=size
    assert cursor==len(payload)
    with os.fdopen(int(os.environ["PAIRS_READY_FD"]),"wb",buffering=0) as stream: stream.write(b"R")
    assert input()=="GO"
    fd=os.open(db,source[0]["flags"]|os.O_CREAT|os.O_EXCL,source[0]["mode"])
    assert fcntl.fcntl(fd,fcntl.F_GETFL)==source[0]["flags"]
    result=[]
    prev=None
    ns=time.monotonic_ns
    cpu=time.thread_time_ns
    for item,data in jobs:
        before=item["start"]
        if item["phase"]=="commit" and prev["phase"]=="init":
            time.sleep((transaction["start"]-prev["end"])/1e9)
            begin=ns(); cpu_begin=cpu()
            before=transaction["start"]
        elif prev is not None:
            before=prev["end"]
        if style=="paced" and item["phase"]=="commit":
            gap=item["start"]-before
            if gap>0: time.sleep(gap/1e9)
        start=ns(); cpu_start=cpu()
        returned=os.pwrite(fd,data,item["offset"]) if item["op"]=="pwrite" else (os.fsync(fd) or 0)
        end=ns(); spent=cpu()-cpu_start
        assert returned==item["size"]
        result.append(dict(item,start=start,end=end,cpu=spent,tid=os.getpid()))
        prev=item
    if style=="paced":
        time.sleep(max(0,transaction["end"]-prev["end"])/1e9)
    finish=ns()
    result.append(dict(transaction,tid=os.getpid(),start=begin,end=finish,cpu=cpu()-cpu_begin))
    os.close(fd)
    for row in result: print("CR",*(row[k] for k in FIELDS),sep="\t")


def inputs(prior):
    return dict(small=prior/"diagnostic/small.def",filler=DESIGN/"result/iPL_filler_result.def",
                routed_irt=DESIGN/"result/iRT_result.def")


def capture(folder,base,prior):
    def run(spec):
        (case,source),core=spec
        job=folder/("capture-"+case)
        job.mkdir()
        with (job/"log").open("x") as stream:
            subprocess.run(["taskset","-c",str(core),base/"release/iEDA","-script",DRIVER],cwd=job,
                env=dict(environment(),INPUT_DEF=str(source),PERF_MODE="write",EDADB_DB_PATH=str(job/"seed.db"),
                         LD_PRELOAD=f"{folder}/trace.so:{base}/checkpoint.so",CR_PAYLOAD=str(job/"payload.bin")),
                stdout=stream,stderr=subprocess.STDOUT,check=True)
    with open("/tmp/all-nested-snapshot.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with ThreadPoolExecutor(3) as pool: list(pool.map(run,zip(inputs(prior).items(),(2,4,6))))


def stats(rows,product):
    tx=pick(rows,"commit"); io=[r for r in calls(rows) if r["phase"]=="commit"]
    assert io[-3]["op"]=="fsync" and io[-2]["size"]==4096 and io[-2]["offset"] in (4096,8192) and io[-1]["op"]=="fsync"
    assert len({r["tid"] for r in rows})==1
    assert tx["start"]<=io[0]["start"] and tx["end"]>=io[-1]["end"]
    assert all(a["end"]<=b["start"] for a,b in zip(io,io[1:]))
    assert sum(r["op"]=="fsync" for r in io)==2
    dur=lambda r:r["end"]-r["start"]
    writes=[r for r in io if r["op"]=="pwrite"]
    write_ns=sum(map(dur,writes))
    first,last=map(dur,(io[-3],io[-1]))
    wall=dur(tx)
    out=dict(commit_ms=wall,first_sync_ms=first,header_sync_ms=last,pwrite_ms=write_ns,
             other_ms=wall-first-last-write_ns,thread_cpu_ms=tx["cpu"],sync_ms=first+last)
    if product:
        cp=pick(rows,"checkpoint"); tables=[r for r in rows if r["op"]=="table"]
        assert len(tables)==15 and tx["start"]<=cp["start"]<=io[-3]["start"]<io[-1]["end"]<=cp["end"]<=tx["end"]
        assert all(cp["start"]<=r["start"]<=r["end"]<=cp["end"] for r in tables)
        assert all(a["end"]<=b["start"] for a,b in zip(tables,tables[1:]))
        table_io=sum(dur(w) for w in writes if any(r["start"]<=w["start"]<=w["end"]<=r["end"] for r in tables))
        out.update(checkpoint_ms=dur(cp),table_ex_io_ms=sum(map(dur,tables))-table_io,
                   table_cpu_ms=sum(r["cpu"] for r in tables),outside_checkpoint_ms=wall-dur(cp))
    return {k:round(v/1e6,6) for k,v in out.items()}


def bench(folder,base,prior,freeze):
    lock=open("/tmp/all-nested-snapshot.lock","a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cli=freeze/"duck-sql"
    staged=prior/"formal/driver.tcl"
    tables=sql(cli,freeze/"duckdb-roundtrip/filler/design.db","SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()
    assert len(tables)==15
    cases=inputs(prior)
    styles=("db","raw","paced")
    cpus,coordinator=bench_barrier.allocate(2,len(cases)*len(styles))
    os.sched_setaffinity(0,{coordinator})
    capture_hash={};train={};refs={};stacks={}
    for case in cases:
        seed=folder/("capture-"+case)
        train[case]=records((seed/"log").read_text())
        refs[case]=(prior/"diagnostic/0-small-late/design.db") if case=="small" else freeze/"duckdb-roundtrip"/case/"design.db"
        equal_db(cli,refs[case],seed/"seed.db",tables)
        capture_hash[case]=sha(seed/"seed.db")
        stacks[case]=[]
        for phase,body in re.findall(r"CR_STACK\t(\w+)\n(.*?)CR_STACK_END",(seed/"log").read_text(),re.S):
            frames=[r.split("(")[1].split("+")[0] for r in body.splitlines() if "libduckdb.so(" in r and "(" in r]
            stacks[case].append(dict(phase=phase,frames=frames))
        assert [r["phase"] for r in stacks[case]]==["init","commit","commit"]
        assert all(any("WriteHeader" in s for s in r["frames"]) and any("CommitTransaction" in s for s in r["frames"])
                   for r in stacks[case][1:])
    (folder/"stacks.json").write_text(json.dumps(stacks,indent=2)+"\n")
    manifest=dict(rounds=6,cpu=2,threads=1,checkpoint_mib=1,product=sha(base/"release/iEDA"),
        libduckdb=sha(Path("/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6/libduckdb.so")),probe=sha(folder/"trace.so"),
        volume=subprocess.check_output(["findmnt","-T",folder,"-no","SOURCE,FSTYPE"],text=True).strip(),
        inputs={case:sha(path) for case,path in cases.items()},capture_db_sha256=capture_hash,
        capture_payload_sha256={case:sha(folder/("capture-"+case)/"payload.bin") for case in cases})
    (folder/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    perms=list(itertools.permutations(styles))
    with (folder/"samples.tsv").open("x") as sample_out,(folder/"events.tsv").open("x") as event_out:
        writer=None; events=csv.writer(event_out,delimiter="\t",lineterminator="\n")
        events.writerow(["round","case","arm",*FIELDS])
        recipes={case:folder/("capture-"+case)/"log" for case in cases}
        for block in range(7):
            rotation=block%len(ARGS)
            order=[(case,arm) for case in (ARGS[rotation:]+ARGS[:rotation]) for arm in perms[(block-1+ARGS.index(case))%6]]
            jobs=[]
            for idx,(case,arm) in enumerate(order):
                job=folder/f"{block}-{case}-{arm}"
                job.mkdir()
                env=dict(environment(),APP=str(base/"release/iEDA"),DRIVER=str(staged),EDADB_DB_PATH=str(job/"design.db"),
                         INPUT_DEF=str(cases[case]),PERF_MODE="write",ARM=arm,CASE=case,FOLDER=str(folder),RECIPE=str(recipes[case]),
                         RUNNER=str(Path(__file__).resolve()))
                if arm=="db": env["LD_PRELOAD"]=f"{folder}/trace.so:{base}/checkpoint.so"
                jobs.append((job,cpus[idx],env))
            bench_barrier.wave(["sh","-c",'if [ "$ARM" = db ]; then exec "$APP" -script "$DRIVER"; fi; exec python3 -B "$RUNNER" raw "$FOLDER" "$CASE" "$ARM" "$EDADB_DB_PATH" "$RECIPE"'],jobs,"command",2)
            for (case,arm),(job,_,_) in zip(order,jobs):
                path=job/"command.log";log=path.read_text();rows=records(log)
                assert shape(rows)==shape(train[case]),(case,arm,shape(rows))
                if arm=="db":
                    assert [s for s in log.splitlines() if s.startswith("BENCH_TXN")]==["BENCH_TXN\tBEGIN TRANSACTION;","BENCH_TXN\tCOMMIT;"]
                    assert log.count("BENCH_CHECKPOINT\t1.0 MiB")==1
                    recipes[case]=path
                else: assert sha(job/"design.db")==capture_hash[case],job
                assert not Path(str(job/"design.db")+".wal").exists()
                equal_db(cli,refs[case],job/"design.db",tables)
                summary=dict(round=block,case=case,arm=arm,**stats(rows,arm=="db"),log_sha256=sha(path))
                if not writer:
                    keys=["round","case","arm",*stats(train[case],True),"log_sha256"]
                    writer=csv.DictWriter(sample_out,keys,delimiter="\t",lineterminator="\n");writer.writeheader()
                writer.writerow(summary)
                for r in rows: events.writerow([block,case,arm,*(r[k] for k in FIELDS)])
            sample_out.flush();event_out.flush();print("round",block,"verified",flush=True)


if __name__=="__main__":
    if sys.argv[1]=="raw":
        _,_,folder,case,style,db,recipe=sys.argv
        raw(Path(folder),case,style,db,recipe)
    elif sys.argv[1]=="capture": capture(*(Path(p).resolve() for p in sys.argv[2:]))
    elif sys.argv[1]=="bench": bench(*(Path(p).resolve() for p in sys.argv[2:]))
