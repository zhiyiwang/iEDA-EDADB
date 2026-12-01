"""Recompute reported timings from the three independent experiments."""
import csv
from pathlib import Path
from statistics import median
import sys

root=Path(sys.argv[1])
def groups(file,keys,value,rounds):
    grouped={}
    with (root/file).open() as stream:
        for row in csv.DictReader(stream,delimiter="\t"):
            index=int(row["round"])
            key=tuple(row[name] for name in keys)
            records=grouped.setdefault(key,{})
            if index in records: raise ValueError("duplicate "+str(key))
            records[index]=float(row[value])
    for records in grouped.values():
        if set(records)!=set(range(rounds+1)): raise ValueError("incomplete rounds")
        del records[0]
    return grouped
print("scope\troute\tstage\tmedian_ms\tmin_ms\tmax_ms")
def emit(scope,route,stage,values):
    print(scope,route,stage,*[f"{fn(values):.3f}" for fn in (median,min,max)],sep="\t")
whole=groups("whole.tsv",("route","stage"),"ms",4)
for (route,phase),records in sorted(whole.items()):
    emit("whole",route,phase,records.values())
for route,phase in sorted(whole):
    if route=="hybrid":
        emit("whole","hybrid_minus_sqlite",phase,[val-whole["sqlite",phase][idx] for idx,val in whole[route,phase].items()])
for (case,route,phase),records in sorted(groups("units.tsv",("case","route","phase"),"ms",4).items()):
    emit(case,route,phase,records.values())
for (family,mode),records in sorted(groups("families.tsv",("family","route"),"write_data_ms",5).items()):
    emit(family,mode,"write_data",records.values())
