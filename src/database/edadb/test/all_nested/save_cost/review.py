"""Audit the crossed samples and calculate paired command deltas and independent file I/O."""
import csv
from pathlib import Path
from statistics import median
import sys


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def index(folder,cases,rounds):
    samples=rows(folder/"samples.tsv")
    cells={(int(row["round"]),row["case"],row["arm"]):row for row in samples}
    expected={(n,case,arm) for n in range(rounds+1) for case in cases for arm in ("late","early")}
    if set(cells)!=expected or len(cells)!=len(samples):
        raise ValueError(f"incomplete {folder}")
    return cells


def main(root):
    cases=("filler","routed_irt")
    formal=index(root/"formal",cases,6)
    print("FRESH PRODUCT: six measured pairs; medians in ms")
    for case in cases:
        fast=[]
        for metric in ("command_ms","init_ms","create_ms","data_ms","commit_ms","exit_ms"):
            late,early=([float(formal[n,case,arm][metric]) for n in range(1,7)] for arm in ("late","early"))
            gains=[1-right/left for left,right in zip(late,early)]
            print(case,metric,*(f"{median(values):.2f}" for values in (late,early)),f"{100*median(gains):+.2f}%",sum(g>0 for g in gains),"/6")
            if metric=="command_ms": fast=gains
        print(case,"retention gate",median(fast)>=.02 and sum(g>0 for g in fast)>=5)
    if not (root/"diagnostic/samples.tsv").exists(): return
    cells=index(root/"diagnostic",(*cases,"small"),3)
    events=rows(root/"diagnostic/events.tsv")
    event_keys={(int(row["round"]),row["case"],row["arm"]) for row in events}
    if event_keys!=set(cells): raise ValueError("incomplete I/O evidence")
    print("DIAGNOSTIC: separate runs, medians in ms; byte counts are returned bytes")
    for case in ("small",*cases):
        for arm in ("late","early"):
            stages=("init","commit","close","other","commit+close")
            measures={s:[] for s in stages}
            for n in range(1,4):
                group=[e for e in events if (int(e["round"]),e["case"],e["arm"])==(n,case,arm)]
                for s in stages:
                    part=[e for e in group if e["stage"] in (("commit","close") if s=="commit+close" else (s,))]
                    sync=[e for e in part if e["call"] in ("fsync","fdatasync")]
                    writes=[e for e in part if e["call"] in ("write","pwrite")]
                    if len(sync)+len(writes)!=len(part): raise ValueError("unknown call")
                    measures[s].append((sum(e["file"]=="main" for e in sync),sum(e["file"]=="wal" for e in sync),
                        sum(int(e["end_ns"])-int(e["start_ns"]) for e in sync)/1e6,
                        *(sum(int(e["returned"]) for e in writes if e["file"]==target) for target in ("main","wal"))))
            samples=[cells[n,case,arm] for n in range(1,4)]
            print(case,arm,"init/open/commit/close/command",*(f"{median(float(r[k]) for r in samples):.2f}"
                  for k in ("init_ms","open_ms","commit_ms","close_ms","command_ms")))
            for s in stages:
                print(" ",s,"main_sync/wal_sync/sync_ms/main_bytes/wal_bytes",*(f"{median(v):g}" for v in zip(*measures[s])))
            walls=[float(r["commit_ms"])+float(r["close_ms"]) for r in samples]
            fractions=[100*measure[2]/wall for measure,wall in zip(measures["commit+close"],walls)]
            shares=[100*measure[2]/float(r["commit_ms"]) for measure,r in zip(measures["commit"],samples)]
            print("  commit sync_share_pct",f"{median(shares):.1f}")
            print("  commit+close wall_ms/sync_share_pct",f"{median(walls):.2f}",f"{median(fractions):.1f}")


if __name__=="__main__":
    main(Path(sys.argv[1]))
