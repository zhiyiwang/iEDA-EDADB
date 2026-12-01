import argparse
import csv
from contextlib import ExitStack
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
from time import monotonic

parser = argparse.ArgumentParser()
parser.add_argument("bin", type=Path)
parser.add_argument("out", type=Path)
parser.add_argument("defs", nargs="+", type=Path)
parser.add_argument("--rounds",type=int,default=6)
parser.add_argument("--cpu",type=int,default=2)
parser.add_argument("--single-commit",action="store_true")
args = parser.parse_args()
if args.rounds < 1:
    parser.error("rounds must be positive")
args.bin, args.out = args.bin.resolve(), args.out.resolve()
args.out.mkdir()
here = Path(__file__).resolve().parent
root = Path(subprocess.check_output(["git","rev-parse","--show-toplevel"],cwd=here,text=True).strip())
env = dict(os.environ,FOUNDRY_DIR=str(root/"scripts/foundry/sky130"),SDC_FILE="/dev/null",
           EDADB_BENCH_DUCKDB_THREADS="1",EDADB_STAGE_TIMING="0",IEDA_EDADB_READ_MODE="ordered")
lefs = subprocess.check_output(["tclsh"],input=f"source {root}/scripts/design/sky130_gcd/script/DB_script/db_path_setting.tcl\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {{puts $f}}\n",
                               text=True,env=env).splitlines()
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def prepare(stack, folder, tag, phase, route, database, design, output, cpu):
    binary = args.bin/("sqlite" if route == "sqlite" else "duckdb")
    cmd = ["taskset","-c",str(cpu),binary,phase,route,database,design,output,
           here/("sqlite.sql" if route=="sqlite" else "duckdb.sql"),*lefs]
    log = folder/(tag+".log")
    read_fd,write_fd=os.pipe()
    stream=stack.enter_context(log.open("w"))
    ready=stack.enter_context(os.fdopen(read_fd,"rb",buffering=0))
    try:
        worker=subprocess.Popen(cmd,stderr=subprocess.STDOUT,stdout=stream,stdin=subprocess.PIPE,
                                env=dict(env,NET_BENCH_READY_FD=str(write_fd)),pass_fds=(write_fd,),cwd=folder)
    finally:
        os.close(write_fd)
    def cleanup():
        if worker.poll() is None: worker.kill()
        worker.wait()
        worker.stdin.close()
    stack.callback(cleanup)
    return worker,ready,log

def await_ready(task):
    worker,ready,log=task
    if ready.read(1)!=b"R":
        raise RuntimeError(f"setup failed: {log}\n{log.read_text()[-1800:]}")
    os.sched_setaffinity(worker.pid,{args.cpu})

def measure(task):
    worker,_,log=task
    worker.stdin.write(b"G")
    worker.stdin.flush()
    _,status,usage=os.wait4(worker.pid,0)
    worker.returncode=os.waitstatus_to_exitcode(status)
    if worker.returncode:
        raise RuntimeError(f"measurement failed: {log}\n{log.read_text()[-1800:]}")
    lines=log.read_text().splitlines()
    fields=next(line for line in lines if line.startswith("SAMPLE\t")).split("\t")
    graph=next((line for line in lines if line.startswith("GRAPH\t")),None)
    backlinks="\n".join(line for line in lines if line.startswith("BACKLINK\t"))
    return float(fields[4]),int(fields[3]),graph,hashlib.sha256(backlinks.encode()).hexdigest(),usage.ru_maxrss

manifest={"cpu":args.cpu,"warmups":1,"rounds":args.rounds,"duck_threads":1,"fixtures":{},
          "ieda":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),
          "core":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root/"src/database/edadb/core",text=True).strip(),
          "binaries":{name:sha(args.bin/name) for name in ("sqlite","duckdb")},
          "lefs":{str(name):sha(name) for name in lefs},
          "source":{p.name:sha(p) for p in here.iterdir() if p.suffix in (".cpp",".py",".sql",".h")}}
routes=("sqlite","duckdb","nested")
orders=list(itertools.permutations(routes))
if args.single_commit:
    routes+=("nested-single",)
    orders=[tuple(routes[(start+offset)%4] for offset in (0,1,3,2)) for start in range(4)]
manifest["orders"]=orders
def core_number(cpu):
    topology=Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
    return tuple((topology/key).read_text().strip() for key in ("physical_package_id","core_id"))
socket=core_number(args.cpu)[0]
cores={core_number(cpu):cpu for cpu in reversed(sorted(os.sched_getaffinity(0))) if core_number(cpu)[0]==socket}
setup_cpus=sorted(cores.values())
manifest["setup_cpus"]=setup_cpus
samples=[]
begin=monotonic()
with (args.out/"samples.tsv").open("w") as stream:
    writer=csv.writer(stream,delimiter="\t",lineterminator="\n")
    writer.writerow(("fixture","round","route","read_ms","write_ms","db_bytes","nets","pins","vias","virtuals","def_sha256","read_peak_kib","write_peak_kib"))
    for source in args.defs:
        source=source.resolve()
        case=source.stem
        folder=args.out/case
        folder.mkdir()
        body=source.read_bytes()
        deps, changed=re.subn(rb"^NETS\s+\d+\s*;.*?^END NETS[ \t]*$",b"NETS 0 ;\nEND NETS",body,flags=re.M|re.S)
        if changed!=1: raise ValueError(f"expected exactly one NETS section: {source}")
        depfile=folder/"dependencies.def"
        depfile.write_bytes(deps)
        canonical=folder/"native.def"
        with ExitStack() as stack:
            oracle=prepare(stack,folder,"native","native","sqlite","-",source,canonical,args.cpu)
            await_ready(oracle)
            _,expected,graph,links,_=measure(oracle)
        digest=sha(canonical)
        manifest["fixtures"][case]={"path":str(source),"sha256":sha(source),"canonical":digest,"graph":graph,
                                   "nets":expected,"dependencies":sha(depfile),"backlinks":links}
        for index in range(args.rounds+1):
            with ExitStack() as stack:
                pairs=[]
                for pos,route in enumerate(orders[(index-1)%len(orders)]):
                    tag=f"{index}-{route}"
                    database=folder/(tag+".db")
                    output=folder/(tag+".def")
                    tasks=[prepare(stack,folder,tag+"-"+op,op,route,database,design,dest,
                                   setup_cpus[(index+2*pos+offset)%len(setup_cpus)])
                           for offset,(op,design,dest) in enumerate([("write",source,"-"),("read",depfile,output)])]
                    pairs.append((route,database,output,*tasks))
                for _,_,_,writer_task,reader_task in pairs:
                    await_ready(writer_task)
                    await_ready(reader_task)
                for route,database,output,writer_task,reader_task in pairs:
                    write,nw,_,_,write_peak=measure(writer_task)
                    read,nr,observed,actual_links,read_peak=measure(reader_task)
                    if (nw,nr,observed,actual_links,sha(output))!=(expected,expected,graph,links,digest):
                        raise ValueError(f"round trip failed for {output}: inspect native and reader logs")
                    record=(case,index,route,read,write,database.stat().st_size,nr,*observed.split("\t")[1:],digest,read_peak,write_peak)
                    writer.writerow(record)
                    stream.flush()
                    if index: samples.append(record)
            print(f"{case} round {index}/{args.rounds} validated, elapsed {monotonic()-begin:.0f}s",flush=True)

with (args.out/"summary.tsv").open("w") as stream:
    writer=csv.writer(stream,delimiter="\t",lineterminator="\n")
    writer.writerow(("fixture","phase","route","median_ms","min_ms","max_ms","median_paired_vs_nested","nested_wins","pairs"))
    for case in manifest["fixtures"]:
        for phase,column in (("read",3),("write",4)):
            for route in routes:
                selected={row[1]:row[column] for row in samples if row[0]==case and row[2]==route}
                nested={row[1]:row[column] for row in samples if row[0]==case and row[2]=="nested"}
                ratios=[value/nested[index] for index,value in selected.items()]
                values=selected.values()
                writer.writerow((case,phase,route,statistics.median(values),min(values),max(values),
                                 round(statistics.median(ratios),4),sum(value>1 for value in ratios),len(ratios)))
manifest["samples_sha256"]=sha(args.out/"samples.tsv")
manifest["summary_sha256"]=sha(args.out/"summary.tsv")
(args.out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
