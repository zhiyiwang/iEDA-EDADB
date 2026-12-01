"""Balanced fresh-process storage units. Workloads and correctness checks are in write_unit.cpp."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser()
for key in ("binary","net_seed","design_seed","out"):
    parser.add_argument(key,type=Path)
args=parser.parse_args()
binary,nets,design,out=(path.resolve() for path in vars(args).values())
out.mkdir()
here=Path(__file__).resolve().parent
ddl=here.parent/"sqlite.sql"
cases=[(f"net-{count}-{storage}",count,storage,
        ("sqlite","nested","sqlite-single","nested-preopen") if storage=="disk"
        else ("sqlite-single","nested")) for count,storage in
       ((0,"disk"),(1,"disk"),(677,"disk"),(0,"memory"),(677,"memory"))]
cases.append(("instance",2604,"disk",("inst-prepare","inst-append")))
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
with (out/"units.tsv").open("x",buffering=1) as stream:
    table=csv.writer(stream,delimiter="\t",lineterminator="\n")
    table.writerow(("round","case","route","phase","ms"))
    for index in range(5):
        for case,count,storage,routes in (cases if index%2 else reversed(cases)):
            order=(0,1,3,2) if len(routes)==4 else (0,1)
            for offset in order:
                route=routes[(index+offset)%len(routes)]
                dest=str(out/f"{index}-{case}-{route}.db") if storage=="disk" else ":memory:"
                process=subprocess.run(["taskset","-c","2",binary,route,dest,
                    design if case=="instance" else nets,str(count),ddl],capture_output=True,text=True,timeout=120)
                if process.returncode: raise RuntimeError(f"{case}/{route}: {process.stderr}")
                timings=dict(line.split("\t")[1:] for line in process.stdout.splitlines() if line.startswith("TIME\t"))
                assert {"open_config","encode_execute","close","total","final_commit","ddl"}<=timings.keys()
                for phase,value in timings.items(): table.writerow((index,case,route,phase,value))
        print(f"unit matrix {index}/4 passed",flush=True)
(out/"manifest.json").write_text(json.dumps(dict(host=os.uname().nodename,cpu=2,rounds=4,warmups=1,
    sha256={str(path):sha(path) for path in (binary,nets,design,ddl,here/"write_unit.cpp",
    here.parent/"store.cpp",Path(__file__),out/"units.tsv")}),indent=2)+"\n")
