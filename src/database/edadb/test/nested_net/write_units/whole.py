"""Locate the end-to-end gap without changing either accepted binary."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/"def_throughput"))
from commands import BASE, PERF, ROOT, sha

parser=argparse.ArgumentParser()
parser.add_argument("hybrid",type=Path)
parser.add_argument("out",type=Path)
args=parser.parse_args()
out=args.out.resolve()
out.mkdir()
base=json.loads(BASE.read_text())
accepted=json.loads((here.parent/"first-write/command-manifest.json").read_text())
bins={"sqlite":Path(base["binaries"]["sqlite"]["path"]), "hybrid":args.hybrid.resolve()}
workspace=ROOT/"scripts/design/sky130_gcd"
source=workspace/"result/iPL_filler_result.def"
driver=PERF/"benchmark.tcl"
assert all(sha(path)==accepted["binaries"][route] for route,path in bins.items())
assert sha(source)==accepted["source_sha256"] and sha(driver)==accepted["driver_sha256"]
env=dict(os.environ,WORKSPACE=str(workspace),CONFIG_DIR=str(workspace/"iEDA_config"),
         FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"),DESIGN_TOP="gcd",DESIGN_TCL_SCRIPT_DIR=str(workspace/"script"),
         TCL_SCRIPT_DIR=str(workspace/"script"),INPUT_DEF=str(source),NETLIST_FILE="/dev/null",SDC_FILE="/dev/null",
         SPEF_FILE="/dev/null",EDADB_BENCH_DUCKDB_THREADS="1",IEDA_EDADB_READ_MODE="ordered",EDADB_STAGE_TIMING="1")
for name in ("NET_WRITE_STAGES","NET_WRITE_FAIL_AFTER_APPEND","LD_PRELOAD"):
    env.pop(name,None)
with (out/"whole.tsv").open("x",buffering=1) as stream:
    writer=csv.writer(stream,delimiter="\t",lineterminator="\n")
    writer.writerow(("round","route","stage","ms"))
    for index in range(5):
        for route in (list(bins) if index%2 else reversed(bins)):
            db=out/f"{index}-{route}.db"
            for mode in (("write","read") if index==4 else ("write",)):
                export=out/f"{index}-{route}.def"
                log=out/f"{index}-{route}-{mode}.log"
                with log.open("x") as capture:
                    subprocess.run(["taskset","-c","2",bins[route],"-script",driver],cwd=out,stdout=capture,
                        stderr=subprocess.STDOUT,env=dict(env,PERF_MODE=mode,EDADB_DB_PATH=str(db),OUTPUT_DEF=str(export)),
                        check=True,timeout=180)
                content=log.read_text()
                if route=="hybrid": assert content.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1")==1
                if mode=="read":
                    assert sha(export)==base["canonical_sha256"]
                    continue
                details={key:int(ns)/1e6 for key,ns in re.findall(r"^EDADB_DETAIL\twrite\t([^\t]+)\tns\t(\d+)\t1$",content,re.M)}
                stages={key:int(ns)/1e6 for key,ns in re.findall(r"^EDADB_STAGE\twrite\t([^\t]+)\tns\t(\d+)$",content,re.M)}
                elapsed=int(re.search(r"^EDADB_PERF\tedadb_write\t(\d+)$",content,re.M)[1])/1000
                roots={key:value for key,value in details.items() if key.startswith("adapter.root.")}
                assert len(roots)==15
                phases={"full":elapsed,"init":stages["init"],"create":stages["create"],
                        "data_begin":details["adapter.transaction.begin"],**roots,
                        "data_commit":details["adapter.transaction.commit"]}
                phases["unattributed"]=elapsed-sum(value for key,value in phases.items() if key!="full")
                phases["non_net_roots"]=sum(value for key,value in roots.items() if key!="adapter.root.Net")
                for key,value in phases.items(): writer.writerow((index,route,key,round(value,6)))
        print(f"whole writes {index}/4 passed",flush=True)
