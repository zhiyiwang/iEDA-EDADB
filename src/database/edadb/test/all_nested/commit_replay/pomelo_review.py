"""Validate completeness and compute paired DB/native elapsed ratios (lower is faster)."""
import csv
import itertools
import json
from pathlib import Path
from statistics import median
import sys

from pomelo_baselines import CASES, ORACLE, ROLES, parse, sha


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream,delimiter="\t"))


def report(folder, logs=None):
    meta = json.loads((folder/"manifest.json").read_text())
    assert meta["rounds_verified"]==10 and meta["host"]=="pomelo" and meta["oracle"]==ORACLE
    rows = read(folder/"samples.tsv")
    idx = {(int(row["block"]),row["design"],row["op"],row["role"]):row for row in rows}
    assert len(rows)==120 and set(idx)==set(itertools.product(range(10),CASES,("read","write"),ROLES))
    checks = read(folder/"checks.tsv")
    assert [(int(row["block"]),row["design"]) for row in checks]==[
        (block,design) for block in range(10) for design in CASES[::1 if block%2 else -1]]
    for row in checks:
        assert row["native_def_sha256"]==ORACLE[row["design"]] and int(row["duckdb_tables"])==15
        assert int(row["sqlite_tables"])>15 and int(row["sqlite_bytes"])>0 and int(row["duckdb_bytes"])>0
    for (block,design,op,role),row in idx.items():
        assert row["stage"]==("warmup" if block==0 else "diagnostic" if block>6 else "formal")
        if logs:
            log = logs/f"{block}-{design}-{role}"/(op+".log")
            assert sha(log)==row["log_sha"]
            metrics = parse(log,role,op,block>6)
            assert all(row[key]==("" if value is None else str(value)) for key,value in metrics.items())
    for design,op in itertools.product(CASES,("read","write")):
        for role in ROLES:
            formal = [idx[block,design,op,role] for block in range(1,7)]
            assert sorted(int(row["position"]) for row in formal)==[1,1,2,2,3,3]
            diag = [idx[block,design,op,role] for block in range(7,10)]
            times = [float(row["command_ms"]) for row in formal]
            ratios = [value/float(idx[block,design,op,"native"]["command_ms"]) for block,value in enumerate(times,1)]
            phases = [median(float(row[key]) for row in diag) for key in
                      ("init_ms","create_ms","data_ms","schema_commit_ms","data_commit_ms","remainder_ms")
                      if diag[0][key]]
            data_key = "command_ms" if role=="native" else "data_ms"
            data_ratios = [float(row[data_key])/float(idx[block,design,op,"native"]["command_ms"])
                           for block,row in enumerate(diag,7)]
            print(design,op,role,"command/paired-ratio/range",*(f"{val:.3f}" for val in (median(times),median(ratios),min(times),max(times))),
                  "diag(command/init/DDL/data/schema-commit/data-commit/rest)",*(f"{val:.3f}" for val in [median(float(row["command_ms"]) for row in diag)]+phases),
                  f"paired-data-ratio={median(data_ratios):.3f}")


if __name__=="__main__":
    report(*(Path(arg) for arg in sys.argv[1:]))
