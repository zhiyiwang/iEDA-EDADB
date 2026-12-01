"""Recompute paired comparisons; round zero is never a performance sample."""
import csv
import json
import math
from pathlib import Path
from statistics import median
import sys


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def export_phases(folder):
    with (folder/"phases.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow("design round arm init_ms create_ms rw_ms commit_ms command_ms".split())
        for row in rows(folder/"samples.tsv"):
            if row["arm"] not in ("Wold","Wnew"):
                continue
            path = folder/"{round}-{design}-{arm}/command.log".format(**row)
            values = {p[2]: int(p[4])/1e6 for p in (s.split("\t") for s in path.read_text().splitlines())
                      if len(p)==5 and p[:2]==["EDADB_STAGE","write"] and p[3]=="ns"}
            if abs(values["write"]-float(row["rw_ms"])-float(row["commit_ms"]))>0.00001:
                raise ValueError(f"write stage mismatch in {path}")
            writer.writerow([row["design"],row["round"],row["arm"],f"{values['init']:.6f}",f"{values['create']:.6f}",
                             row["rw_ms"],row["commit_ms"],row["command_ms"]])


def main(folder):
    manifest = json.loads((folder/"manifest.json").read_text())
    rounds = manifest["rounds"]
    samples = rows(folder/"samples.tsv")
    vals = {(r["design"], r["arm"], int(r["round"])):r for r in samples}
    cases = ("filler","routed_irt")
    arms = ("W0","WI","WIN","Wold","Wnew","R0","RC")
    expected = {(case,arm,i) for case in cases for arm in arms for i in range(rounds+1)}
    if vals.keys()!=expected or len(samples)!=len(vals) or len(samples)!=manifest["verified_outputs"]:
        raise ValueError("incomplete sample set")
    path = folder/"phases.tsv"
    if path.exists():
        phases = rows(path)
        phase_rows = {(r["design"],r["arm"],int(r["round"])):r for r in phases}
        if len(phase_rows)!=len(phases) or set(phase_rows)!={key for key in expected if key[1] in ("Wold","Wnew")}:
            raise ValueError("incomplete product phase samples")
        columns = ("init_ms","create_ms","rw_ms","commit_ms","command_ms")
        for key,row in phase_rows.items():
            if any(float(row[col])!=float(vals[key][col]) for col in columns[2:]):
                raise ValueError(f"inconsistent phase times: {key}")
            if not all(math.isfinite(float(row[col])) and float(row[col])>=0 for col in columns):
                raise ValueError(f"invalid phase times: {key}")
        print("product phases (ms):", *columns)
        for case in cases:
            for arm in ("Wold","Wnew"):
                print(case, arm, *(f"{median(float(phase_rows[case,arm,i][col]) for i in range(1,rounds+1)):.2f}"
                                   for col in columns))
    print("design/pair  base→candidate RW ms | paired % saved | wins | family ms | cmd ms | peak MiB")
    for case in cases:
        for first,second,family in (("W0","WI","instance_ms"),("WI","WIN","net_ms"),
                                     ("Wold","Wnew","net_ms"),("R0","RC","instance_ms")):
            def series(arm,column):
                return [float(vals[case,arm,i][column]) for i in range(1,rounds+1)]
            def medpair(column,scale=1):
                return "/".join(f"{median(series(a,column))/scale:.2f}" for a in (first,second))
            ratios = [right/left for left,right in zip(series(first,"rw_ms"), series(second,"rw_ms"))]
            if not all(math.isfinite(value) and value>0 for value in ratios):
                raise ValueError("invalid times")
            print(f"{case} {first}/{second}: {medpair('rw_ms')} | {100*(1-median(ratios)):.2f} | "
                  f"{sum(value<1 for value in ratios)}/{rounds} | {medpair(family)} | {medpair('command_ms')} | {medpair('rss_kib',1024)}")
    diagnostics = rows(folder/"net.tsv")
    for case in cases:
        timings = {(int(r["round"]),r["slot"]):int(r["ns"])/1e6 for r in diagnostics if r["design"]==case}
        if set(timings)!={(i,slot) for i in range(4) for slot in ("0","1","2","3","4","5","family")}:
            raise ValueError("incomplete Net scopes")
        if not all(int(r["calls"]) == (1 if r["slot"]=="family" else 677) for r in diagnostics if r["design"]==case):
            raise ValueError("unexpected Net counts")
        print(case, "Net ms: ", {slot:round(median(timings[i,slot] for i in range(1,4)),3)
                                for slot in ("0","1","2","3","4","5","family")})


if __name__=="__main__":
    if sys.argv[2:]==["--export-phases"]:
        export_phases(Path(sys.argv[1]))
    main(Path(sys.argv[1]))
