"""Single-sample capacity trials: one whole in-memory design, never shard or swap."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

from gb_fixture import digest
from pomelo_baselines import parse

GIB=1<<30


def memory():
    values=dict(re.findall(r"^(MemAvailable|MemTotal):\s+(\d+)",Path("/proc/meminfo").read_text(),re.M))
    available=int(values["MemAvailable"])*1024
    memberships=Path("/proc/self/cgroup").read_text().splitlines()
    unified=next((line[3:] for line in memberships if line.startswith("0::")),None)
    if unified:
        root=Path("/sys/fs/cgroup")
        group=root/unified.lstrip("/")
        for path in [group,*group.parents]:
            if path!=root and root not in path.parents:
                break
            if (path/"memory.max").is_file():
                limit=(path/"memory.max").read_text().strip()
                if limit!="max":
                    available=min(available,int(limit)-int((path/"memory.current").read_text()))
    for line in memberships:
        _,controllers,group=line.split(":",2)
        if "memory" not in controllers.split(","):
            continue
        root=Path("/sys/fs/cgroup/memory")
        leaf=root/group.lstrip("/")
        for path in [leaf,*leaf.parents]:
            if path!=root and root not in path.parents:
                break
            if (path/"memory.limit_in_bytes").is_file():
                available=min(available,int((path/"memory.limit_in_bytes").read_text())-int((path/"memory.usage_in_bytes").read_text()))
    return available


def append(path,row):
    with path.open("a") as stream:
        print(json.dumps(row,sort_keys=True),file=stream,flush=True)


def reserve_bytes(available,capacity):
    return max(16*GIB,available//10) if capacity else max(12*GIB,available//6)


def command(binary,driver,env,folder,phase,capacity,runtime=None):
    log=folder/(phase+".log")
    initial=memory()
    reserve=reserve_bytes(initial,capacity)
    if initial<reserve+2*GIB:
        raise RuntimeError("insufficient available memory to launch")
    peak=0
    reason=""
    start=time.monotonic()
    with log.open("xb",buffering=0) as sink:
        prefix=["taskset","-c","2"]
        if runtime is not None:
            env=env.copy()
            prefix.extend([runtime/"ld-linux-x86-64.so.2","--inhibit-cache","--library-path",
                           env.pop("LD_LIBRARY_PATH")+":"+str(runtime)])
            preload=env.pop("LD_PRELOAD",None)
            if preload:
                prefix.extend(["--preload",preload])
        child=subprocess.Popen([*prefix,binary,"-script",driver],env=env,cwd=folder,
                               stdout=sink,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            tick=0
            while child.poll() is None:
                try:
                    state=Path(f"/proc/{child.pid}/status").read_text()
                except FileNotFoundError:
                    break
                rss={name:int(size)*1024 for name,size in re.findall(r"^(VmRSS|VmHWM|VmSwap):\s+(\d+)",state,re.M)}
                peak=max(peak,rss.get("VmHWM",0))
                left=memory()
                if rss.get("VmSwap",0) or left<reserve:
                    reason=f"resource guard: available={left}, reserved={reserve}, process_swap={rss.get('VmSwap',0)}"
                    os.killpg(child.pid,signal.SIGTERM)
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid,signal.SIGKILL)
                    break
                if not tick%30:
                    append(folder/"monitor.jsonl",dict(phase=phase,seconds=round(time.monotonic()-start),
                        rss=rss.get("VmRSS",0),peak=peak,available=left,reserve=reserve))
                tick+=1
                time.sleep(1)
        finally:
            if child.poll() is None:
                child.kill()
            code=child.wait()
    if code or reason:
        raise RuntimeError(reason or f"exit={code}: see {log}")
    return peak


def native_or_db(args,scale,role,design,folder):
    work,pack,add=args.work,args.pack,args.add
    source_digest=work/f"oracle-{scale}.sha"
    driver=pack/"benchmark.tcl"
    binary=add/"bin"/role if role in ("native","sqlite") else pack/"bin/iEDA"
    database=folder/"design.db"
    export=folder/"export.def"
    base={key:val for key,val in os.environ.items() if not key.startswith(("EDADB_","IEDA_","BENCH_","LD_PRELOAD"))}
    base.update(DESIGN_TCL_SCRIPT_DIR=str(pack/"script"),FOUNDRY_DIR=str(pack/"foundry"),SDC_FILE="/dev/null",
        LD_LIBRARY_PATH=f"{add}/lib:{pack}/lib",INPUT_DEF=str(design),OUTPUT_DEF=str(export),
        TMPDIR=str(folder),EDADB_DB_PATH=str(database),EDADB_BENCH_DUCKDB_THREADS="1",IEDA_EDADB_READ_MODE="ordered",
        BENCH_CHECKPOINT_MIB="1",EDADB_STAGE_TIMING="0" if role=="native" else "1")
    route="duckdb" if role in ("auto","no_fsst") else role
    peaks=[]
    metrics={}
    for op in (("native",) if role=="native" else ("write","read")):
        env=dict(base,PERF_MODE=op)
        if route=="duckdb":
            env["LD_PRELOAD"]=str(args.codec if op=="write" else pack/"lib/checkpoint.so")
            if op=="write":
                env["BENCH_FORCE_COMPRESSION"]=role
        peaks.append(command(binary,driver,env,folder,op,args.capacity,getattr(args,"runtime",None)))
        log=folder/(op+".log")
        if route=="duckdb" and op=="write":
            assert log.read_text().splitlines().count("BENCH_CODEC\t"+role)==1
        for key in (("read","write") if op=="native" else (op,)):
            metrics[key]=parse(log,route,key,role!="native")
        append(folder/"operations.jsonl",dict(op=op,metrics=metrics.copy(),peak=peaks[-1],log_sha=digest(log)))
    actual=digest(export)
    headers={}
    with export.open("rb") as stream:
        for line in stream:
            if line.startswith((b"NETS ",b"COMPONENTS ",b"PINS ",b"SPECIALNETS ")):
                section,num,_=line.split()
                headers[section.decode()]=int(num)
    fixture=json.loads(design.with_suffix(".json").read_text())
    assert headers==dict(COMPONENTS=fixture["instances"],NETS=fixture["nets"],PINS=fixture["pins"],SPECIALNETS=2),headers
    if role=="native":
        source_digest.write_text(actual+"\n")
    elif actual!=source_digest.read_text().strip():
        raise RuntimeError(f"native DEF oracle mismatch: {actual}")
    if role!="native":
        assert database.stat().st_size and not any(Path(str(database)+suffix).exists() for suffix in (".wal","-wal","-journal"))
    return dict(status="verified",peak_bytes=max(peaks),metrics=metrics,export_sha=actual,
                output_bytes=(export if role=="native" else database).stat().st_size,counts=headers)


def run(args):
    work=args.work
    receipts=work/("capacity.jsonl" if args.capacity else "trials.jsonl")
    primary=work/"trials.jsonl"
    history=[json.loads(line) for line in primary.read_text().splitlines()] if primary.exists() else []
    if args.capacity and receipts.exists():
        history.extend(json.loads(line) for line in receipts.read_text().splitlines())
    seeds={scale:json.loads((work/f"gcd-{scale}gb.json").read_text()) for scale in set(args.sizes)|{1}}
    binaries=[args.add/"bin/native",args.add/"bin/sqlite",args.pack/"bin/iEDA"]
    ids=[digest(path) for path in binaries]
    assert ids==["de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3",
                 "7cb13938db7fb70ef7691f950b865c2aaf2453a4327002eff82d5d6463349a88",
                 "9ba41d0dc66b5c8b6eae20a76f0f778d2db771dcea1561cabf3c670bb4bb59f3"]
    (work/("capacity-config.json" if args.capacity else "config.json")).write_text(json.dumps(dict(host=os.uname().nodename,cpu=2,binaries=ids,library=digest(args.pack/"lib/libduckdb.so"),
        memory_guard="max(16 GiB, 10% available) during probe" if args.capacity else "max(12 GiB, 1/6 available)",
        codec=digest(args.codec),driver=digest(args.pack/"benchmark.tcl"),setup="one process at a time; stage counters enabled for DB",fixtures=seeds),indent=2)+"\n")
    for scale in args.sizes:
        design=work/f"gcd-{scale}gb.def"
        assert design.stat().st_size==seeds[scale]["bytes"] and digest(design)==seeds[scale]["sha256"]
        for role in ("native","auto","no_fsst","sqlite"):
            prior=[row for row in history if row["scale"]==scale and row["role"]==role]
            if prior and (not args.capacity or prior[-1]["status"]!="not_run" or prior[-1].get("capacity_probe")):
                continue
            row=dict(host=os.uname().nodename,scale=scale,role=role,capacity_probe=args.capacity)
            previous=next((r for r in history if r["scale"]==1 and r["role"]==role and r["status"]=="verified"),None)
            available=memory()
            estimate=int(previous["peak_bytes"]*seeds[scale]["bytes"]/seeds[1]["bytes"]) if scale==10 and previous else 0
            if args.capacity and previous:
                estimate=int(previous["peak_bytes"]*seeds[scale]["tiles"]/seeds[1]["tiles"])
            admission=available-reserve_bytes(available,args.capacity)
            if args.capacity:
                admission=min(available,admission*1.10)
            print(f"{scale} GB {role}: available {available/GIB:.1f} GiB; projected peak {estimate/GIB:.1f} GiB",flush=True)
            if scale==10 and not previous:
                row.update(status="not_run",reason="no verified 1 GB capacity measurement")
            elif estimate and estimate>admission:
                row.update(status="not_run",reason="projected from 1 GB; exceeds admission budget",estimated_peak=estimate,available=available)
            elif role!="native" and not (work/f"oracle-{scale}.sha").exists():
                row.update(status="not_run",reason="native oracle unavailable")
            elif shutil.disk_usage(work).free < design.stat().st_size*8:
                row.update(status="not_run",reason="insufficient disk headroom")
            else:
                folder=work/f"{scale}gb-{role}"
                folder.mkdir()
                try:
                    row.update(native_or_db(args,scale,role,design,folder))
                except Exception as err:
                    row.update(status="failed",reason=repr(err))
            append(receipts,row)
            history.append(row)
            print(scale,role,row["status"],row.get("reason",""),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("work","pack","add","codec"):
        parser.add_argument(name,type=lambda arg:Path(arg).resolve())
    parser.add_argument("--sizes",type=int,nargs="+",default=[1,10])
    parser.add_argument("--capacity",action="store_true",help="Probe a deferred 10 GB route with swap and shared-host headroom checks")
    options=parser.parse_args()
    if options.capacity and options.sizes!=[10]:
        parser.error("--capacity requires --sizes 10")
    run(options)
