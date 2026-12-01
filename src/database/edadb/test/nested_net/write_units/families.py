"""Separate timings from interposed counts; reproduce counts on the unchanged hybrid command."""
from collections import Counter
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
from commands import PERF,ROOT,sha

parser=argparse.ArgumentParser()
for name in ("unit","probe","seed","hybrid","out"):parser.add_argument(name,type=Path)
args=parser.parse_args()
unit,probe,seed,hybrid,out=(path.resolve() for path in vars(args).values())
out.mkdir()
routes=["exact","wide","null","backend","append"]
families=("iInstSD","iSpecNetSD")
def command(family,route,**extra):
    result=subprocess.run(["taskset","-c","2",unit,seed,family,route],capture_output=True,text=True,
                          env=dict(os.environ,**extra),timeout=120)
    if result.returncode: raise RuntimeError(result.stderr[-1500:])
    fields=result.stdout.strip().split("\t")
    assert fields[:3]==["UNIT",family,route]
    return fields[3:],result.stderr
def counts(log):
    return Counter((table.strip('"'),kind) for kind,table in re.findall(r"^INSERT_PROBE\t(\w+)\t([^\n]+)$",log,re.M))
with (out/"families.tsv").open("x",buffering=1) as stream:
    table=csv.writer(stream,delimiter="\t",lineterminator="\n")
    table.writerow(("round","family","route","rows","write_data_ms"))
    for index in range(6):
        for family in (families if index%2 else reversed(families)):
            for route in routes[index%5:]+routes[:index%5]:
                fields,_=command(family,route)
                table.writerow((index,family,route,*fields))
        print(f"family contrast {index}/5 passed",flush=True)
with (out/"counters.tsv").open("x") as stream:
    table=csv.writer(stream,delimiter="\t",lineterminator="\n")
    table.writerow(("scope","mode","table","executions","rebinds"))
    for family in families:
        for route in routes:
            fields,log=command(family,route,LD_PRELOAD=str(probe))
            values=counts(log)
            assert sum(n for (name,kind),n in values.items() if kind=="execute")==(
                0 if route=="append" else int(fields[0]))
            table.writerow((family,route,"ALL",sum(n for (_,kind),n in values.items() if kind=="execute"),
                            sum(n for (_,kind),n in values.items() if kind=="rebind")))
    workspace=ROOT/"scripts/design/sky130_gcd"
    settings=dict(os.environ,WORKSPACE=str(workspace),CONFIG_DIR=str(workspace/"iEDA_config"),
                  FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"),DESIGN_TOP="gcd",DESIGN_TCL_SCRIPT_DIR=str(workspace/"script"),
                  TCL_SCRIPT_DIR=str(workspace/"script"),INPUT_DEF=str(workspace/"result/iPL_filler_result.def"),
                  NETLIST_FILE="/dev/null",SDC_FILE="/dev/null",SPEF_FILE="/dev/null",EDADB_BENCH_DUCKDB_THREADS="1",
                  EDADB_STAGE_TIMING="0",PERF_MODE="write",EDADB_DB_PATH=str(out/"counter.db"),LD_PRELOAD=str(probe))
    result=subprocess.run(["taskset","-c","2",hybrid,"-script",PERF/"benchmark.tcl"],env=settings,cwd=out,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,check=True,timeout=120)
    assert "EDADB_PERF\tedadb_write" in result.stdout
    values=counts(result.stdout)
    assert values["iInstSD","execute"]==2604
    for name in sorted({name for name,_ in values}):
        table.writerow(("hybrid","product",name,values[name,"execute"],values[name,"rebind"]))
(out/"family-manifest.json").write_text(json.dumps({str(path):sha(path) for path in
    (unit,probe,seed,hybrid,here/"family_unit.cpp",here/"rebind_probe.cpp",Path(__file__),
     out/"families.tsv",out/"counters.tsv")},indent=2)+"\n")
