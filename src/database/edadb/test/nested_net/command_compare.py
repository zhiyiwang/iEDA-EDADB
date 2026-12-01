"""Full Tcl commands; four routes, new files, independent readers, outside-timer DEF oracle."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent/"def_throughput"))
from commands import BASE, PERF, ROOT, sha

parser=argparse.ArgumentParser()
parser.add_argument("hybrid",type=Path)
parser.add_argument("out",type=Path)
parser.add_argument("cli",type=Path)
parser.add_argument("--rounds",type=int,default=4)
parser.add_argument("--instance-appender",action="store_true",
                    help="pair the same hybrid binary OFF/ON instead of measuring legacy DuckDB")
args=parser.parse_args()
out=args.out.resolve()
out.mkdir()
base=json.loads(BASE.read_text())
routes=("native","sqlite","duckdb","hybrid")
bins={key:Path(base["binaries"][key]["path"]) for key in routes[:-1]}
if any(sha(value)!=base["binaries"][key]["sha256"] for key,value in bins.items()):
    raise RuntimeError("baseline binary mismatch")
bins["hybrid"]=args.hybrid.resolve()
if args.instance_appender:
    del bins["duckdb"]
    bins["append"]=bins["hybrid"]
    routes=("native","sqlite","hybrid","append")
workspace=ROOT/"scripts/design/sky130_gcd"
source=workspace/"result/iPL_filler_result.def"
driver=PERF/"benchmark.tcl"
if sha(source)!=base["input_sha256"] or sha(driver)!=base["benchmark_sha256"]:
    raise RuntimeError("unexpected fixture or driver")
env=dict(os.environ,WORKSPACE=str(workspace),CONFIG_DIR=str(workspace/"iEDA_config"),
         FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"),DESIGN_TOP="gcd",DESIGN_TCL_SCRIPT_DIR=str(workspace/"script"),
         TCL_SCRIPT_DIR=str(workspace/"script"),INPUT_DEF=str(source),NETLIST_FILE="/dev/null",SDC_FILE="/dev/null",
         SPEF_FILE="/dev/null",EDADB_BENCH_DUCKDB_THREADS="1",IEDA_EDADB_READ_MODE="ordered",EDADB_STAGE_TIMING="0")
for key in ("LD_PRELOAD","NET_WRITE_FAIL_AFTER_APPEND","NET_WRITE_STAGES","IEDA_DUCKDB_INSTANCE_APPENDER"): env.pop(key,None)
def command(index,route,mode,db,**extra):
    dest=out/f"{index}-{route}-{mode}.def"
    log=dest.with_suffix(".log")
    if mode=="write" and db.exists(): raise FileExistsError(db)
    (db if mode=="read" else source).read_bytes()
    with log.open("x") as stream:
        result=subprocess.run(["taskset","-c","2",bins[route],"-script",driver],cwd=out,stdout=stream,
                              stderr=subprocess.STDOUT,timeout=240,
                              env=dict(env,PERF_MODE=mode,EDADB_DB_PATH=str(db),OUTPUT_DEF=str(dest),
                                       IEDA_DUCKDB_INSTANCE_APPENDER="1" if route=="append" else "0",**extra))
    content=log.read_text(errors="replace")
    if extra:
        if "injected after appender close" not in content or "EDADB_PERF\tedadb_write" in content:
            raise RuntimeError(f"failure not propagated: {log}")
        return result.returncode
    result.check_returncode()
    metrics=re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$",content,re.M)
    if [name for name,_ in metrics]!=(["native_def_read","native_def_write"] if mode=="native" else ["edadb_"+mode]):
        raise RuntimeError(f"incomplete command: {log}")
    if route in ("duckdb","hybrid","append") and content.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1")!=1:
        raise RuntimeError(f"unexpected thread setting: {log}")
    digest=sha(dest) if mode!="write" else ""
    if digest and digest!=base["canonical_sha256"]: raise RuntimeError(f"DEF mismatch: {dest}")
    return [(name,int(us)/1000,digest) for name,us in metrics]
def query(db,sql):
    return subprocess.check_output([args.cli.resolve(),db,sql],text=True).strip()
with (out/"commands.tsv").open("x",buffering=1) as stream:
    table=csv.writer(stream,delimiter="\t",lineterminator="\n")
    table.writerow(("round","route","phase","ms","canonical_def_sha256"))
    for index in range(args.rounds+1):
        for offset in (0,1,3,2):
            route=routes[(index+offset)%4]
            db=out/f"{index}-{route}.db"
            for mode in (("native",) if route=="native" else ("write","read")):
                for row in command(index,route,mode,db): table.writerow((index,route,*row))
        print(f"full commands round {index}/{args.rounds} PASS",flush=True)
tested="append" if args.instance_appender else "hybrid"
db=out/f"{args.rounds}-{tested}.db"
counts=query(db,"SELECT concat((SELECT count(*) FROM Net), ':', (SELECT count(*) FROM iNetSD))")
if counts!="677:0": raise ValueError("incorrect layout "+counts)
if args.instance_appender:
    control=out/f"{args.rounds}-hybrid.db"
    sql=f"ATTACH '{str(control).replace(chr(39),chr(39)*2)}' AS ctrl (READ_ONLY); "
    names=("main.iInstSD","ctrl.main.iInstSD")
    differences=" UNION ALL ".join(f"(SELECT * FROM {left} EXCEPT ALL SELECT * FROM {right})"
                                   for left,right in (names,names[::-1]))
    same=query(db,sql+f"SELECT concat((SELECT count(*) FROM iInstSD),':',(SELECT count(*) FROM ({differences})))")
    if same!="2604:0": raise RuntimeError("Instance records differ: "+same)
failed=out/f"fail-{tested}.db"
status=command("fail",tested,"write",failed,NET_WRITE_FAIL_AFTER_APPEND="1")
tables=query(failed,"SELECT table_name FROM duckdb_tables() ORDER BY table_name").splitlines()
if not tables or "Net" in tables: raise ValueError("nested schema not rolled back")
sql="SELECT "+"+".join(f'(SELECT count(*) FROM "{name}")' for name in tables)
if query(failed,sql)!="0": raise ValueError("partial design survived rollback")
(out/"manifest.json").write_text(json.dumps(dict(binaries={key:sha(path) for key,path in bins.items()},
    source_sha256=sha(source),driver_sha256=sha(driver),commands_sha256=sha(out/"commands.tsv"),cpu=2,
    duck_threads=1,warmups=1,rounds=args.rounds,hybrid_nested_and_relational_roots=counts,
    instance_rows_and_symmetric_difference=same if args.instance_appender else None,
    failure_process_exit=status,rollback_empty_tables=len(tables),rollback_total_rows=0),indent=2)+"\n")
