"""Recompute medians and per-round speedups; round zero is always warm-up."""
import argparse
import csv
from pathlib import Path
from statistics import median

parser=argparse.ArgumentParser()
parser.add_argument("samples",type=Path)
parser.add_argument("commands",type=Path)
args=parser.parse_args()
def read(file):
    with file.open() as stream:
        return [row for row in csv.DictReader(stream,delimiter="\t") if int(row["round"])>0]
net=read(args.samples)
whole=read(args.commands)
def values(rows,route,column,phase=None):
    selected=[row for row in rows if row["route"]==route and
              (phase is None or row["phase"].endswith("_"+phase))]
    result={int(row["round"]):float(row[column]) for row in selected}
    if len(selected)!=len(result) or not result: raise ValueError("missing or duplicate samples")
    return result
def compare(scope,phase,names,candidate,get):
    target=get(candidate)
    for name in names:
        base=get(name)
        if base.keys()!=target.keys(): raise ValueError("unpaired samples")
        ratios=[base[index]/target[index] for index in sorted(base)]
        print(scope,phase,name,f"{median(base.values()):.3f}",candidate,f"{median(ratios):.4f}",
              f"{min(ratios):.4f}",f"{max(ratios):.4f}",sum(r>1 for r in ratios),
              sum(r>=1.5 for r in ratios),len(ratios),sep="\t")
print("scope\tphase\treference\tmedian_ms\tcandidate\tpaired_speedup\tmin\tmax\twins\tat_least_1.5\tpairs")
for phase in ("write","read"):
    compare("net",phase,("sqlite","duckdb","nested","nested-single"),"nested-single",
            lambda name:values(net,name,phase+"_ms"))
    compare("whole",phase,("native","sqlite","duckdb","hybrid"),"hybrid",
            lambda name:values(whole,name,"ms",phase))
