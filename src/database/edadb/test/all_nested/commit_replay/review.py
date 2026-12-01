"""Offline: enforce matched schedules, recompute every phase from events, exclude round zero."""
from run import ARGS, FIELDS, calls, sha, shape, stats
from collections import defaultdict
import csv
import itertools
import json
from pathlib import Path
from statistics import median
import sys


def read(folder,name):
    with (folder/name).open() as stream: return list(csv.DictReader(stream,delimiter="\t"))


def review(folder):
    rows=read(folder,"samples.tsv")
    styles=("db","raw","paced")
    keys=lambda r:(int(r["round"]),r["case"],r["arm"])
    idx={keys(r):r for r in rows}
    assert len(rows)==len(idx) and set(idx)==set(itertools.product(range(7),ARGS,styles))
    grouped=defaultdict(list)
    for row in read(folder,"events.tsv"):
        grouped[keys(row)].append({k:(row[k] if k in ("op","phase") else int(row[k])) for k in FIELDS})
    assert set(grouped)==set(idx)
    for (block,case,arm),ev in grouped.items():
        assert shape(ev)==shape(grouped[0,case,"db"])
        assert all(float(idx[block,case,arm][key])==value for key,value in stats(ev,arm=="db").items())
    kernel=json.loads((folder/"kernel.json").read_text())
    stacks=json.loads((folder/"stacks.json").read_text())
    for case in ARGS:
        ops=calls(grouped[0,case,"db"])
        assert kernel[case]["pwrites"]==sum(event["op"]=="pwrite" for event in ops)
        assert kernel[case]["fsyncs"]==sum(event["op"]=="fsync" for event in ops)==3
        log=folder/f"kernel-{case}.txt"
        if not log.exists(): log=folder/f"kernel-{case}"/"sys.log"
        assert sha(log)==kernel[case]["trace_sha256"]
        assert [stack["phase"] for stack in stacks[case]]==["init","commit","commit"]
        assert all(any("WriteHeader" in frame for frame in row["frames"]) for row in stacks[case][1:])
    for case in ARGS:
        for arm in styles:
            series=lambda col:[float(idx[n,case,arm][col]) for n in range(1,7)]
            cols=["commit_ms","sync_ms","first_sync_ms","header_sync_ms","pwrite_ms","other_ms","thread_cpu_ms"]
            if arm=="db": cols+=["checkpoint_ms","table_ex_io_ms","outside_checkpoint_ms"]
            print(case,arm," ".join(f"{c}={median(series(c)):.2f}" for c in cols),
                "sync_pct=%.1f"%median(100*s/t for s,t in zip(series("sync_ms"),series("commit_ms"))))
        def pairs(a,b,metric):
            return [float(idx[n,case,a][metric])-float(idx[n,case,b][metric]) for n in range(1,7)]
        for arm in ("raw","paced"):
            differences=pairs("db",arm,"sync_ms")
            print(case,"db minus",arm,"paired sync ms (median/min/max)",*(round(func(differences),2) for func in (median,min,max)))
    if not (folder/"columns.tsv").is_file(): return
    cols=read(folder,"columns.tsv"); assert len(cols)==4*3*15
    counts={(int(r["round"]),r["case"],r["table"]) for r in cols}
    tables={r["table"] for r in cols}
    assert len(tables)==15 and counts==set(itertools.product(range(4),ARGS,tables))
    for case in ARGS:
        keys=["table_cpu_ns","write_cpu_ns","analyze_cpu_ns","compress_cpu_ns","other_cpu_ns"]
        def med(values): return median(values)/1e6
        def sums(key,table=None):
            return [sum(int(r[key]) for r in cols if r["case"]==case and int(r["round"])==n and
                        (not table or r["table"]==table)) for n in range(1,4)]
        print(case,"column diagnostics",*(f"{k[:-2]}ms={med(sums(k)):.2f}" for k in keys))
        names={r["table"] for r in cols if r["case"]==case}
        print(case,"top tables (thread CPU ms)",sorted([(name,round(med(sums(keys[0],name)),2)) for name in names],key=lambda t:-t[1])[:4])


if __name__=="__main__": review(Path(sys.argv[1]))
