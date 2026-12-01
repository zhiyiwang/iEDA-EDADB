"""Reproduce the host medians, paired codec ratios and coverage checks."""
import csv
from itertools import product
import json
from pathlib import Path
from statistics import median
import sys

from pomelo_baselines import parse, sha
from scale_trial import ROLES


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream,delimiter="\t"))


def review(folder, logs=None):
    meta=json.loads((folder/"manifest.json").read_text())
    samples=rows(folder/"samples.tsv")
    checks=rows(folder/"checks.tsv")
    index={(int(row["block"]),row["role"],row["op"]):row for row in samples}
    assert len(samples)==len(index)==64 and set(index)==set(product(range(8),ROLES,("read","write")))
    assert meta["verified_rounds"]==8 and len(checks)==8 and meta["fixture"]["tiles"]==16
    assert [int(row["block"]) for row in checks]==list(range(8)) and all(row["oracle"]==meta["oracle"] for row in checks)
    for (block,role,op),row in index.items():
        stage="warmup" if not block else "formal" if block<=4 else "diagnostic"
        assert row["stage"]==stage and float(row["command_ms"])>0
        if logs:
            log=logs/f"{block}-{role}"/f"{op}.log"
            assert sha(log)==row["log_sha"]
            metrics=parse(log,role if role in ("native","sqlite") else "duckdb",op,stage=="diagnostic")
            assert all(row[key]==("" if value is None else str(value)) for key,value in metrics.items())
    print(meta["host"],"full read/write, then: read init/data, write init/DDL/schema commit/data/data commit; ms")
    for role in ROLES:
        def measure(op,key,blocks):
            group=[index[block,role,op][key] for block in blocks]
            return round(median(float(item) for item in group),3) if all(group) else None
        for op in ("read","write"):
            assert sorted(int(index[block,role,op]["position"]) for block in range(1,5))==[1,2,3,4]
        full=[measure(op,"command_ms",range(1,5)) for op in ("read","write")]
        diag=[measure(op,key,range(5,8)) for op,keys in (("read",("init_ms","data_ms")),
            ("write",("init_ms","create_ms","schema_commit_ms","data_ms","data_commit_ms"))) for key in keys]
        print(role,full,diag,"native diag", [measure(op,"command_ms",range(5,8)) for op in ("read","write")] if role=="native" else "")
    for stage,op,key,blocks in [("formal","write","command_ms",range(1,5)),("formal","read","command_ms",range(1,5)),
                                ("diagnostic","write","data_commit_ms",range(5,8))]:
        ratio=[float(index[block,"no_fsst",op][key])/float(index[block,"auto",op][key]) for block in blocks]
        print(stage,op,key,"paired ratios",*[round(num,4) for num in ratio],"median",round(median(ratio),4))
    for op in ("read","write"):
        for reference in ("native","sqlite"):
            ratios=[float(index[block,"auto",op]["command_ms"])/float(index[block,reference,op]["command_ms"]) for block in range(1,5)]
            print(op,"DuckDB auto /",reference,round(median(ratios),4),"faster",sum(item<1 for item in ratios),"/4")
    print("distinct file byte counts", {key:sorted({int(item[key]) for item in checks})
        for key in ("def_bytes","sqlite_bytes","auto_bytes","no_fsst_bytes","fsst_segments")})
    probe=folder/"commit-probe.tsv"
    if probe.exists():
        extra=rows(probe)
        assert len(extra)==6 and {(int(row["block"]),row["mode"]) for row in extra}==set(product(range(3),("auto","no_fsst")))
        for mode in ("auto","no_fsst"):
            group=[row for row in extra if row["mode"]==mode]
            assert all((int(row["fsst_calls"])>0)==(float(row["fsst_cpu_ms"])>0)==(mode=="auto") for row in group)
            print("isolated commit probe",mode,"FSST CPU / fsync / commit ms",
                  *(round(median(float(row[key]) for row in group),3) for key in ("fsst_cpu_ms","sync_ms","commit_ms")))
    return meta


if __name__=="__main__":
    left,right=(review(Path(arg),Path(arg) if (Path(arg)/"0-native/write.log").exists() else None) for arg in sys.argv[1:])
    assert left["host"]!=right["host"] and left["oracle"]==right["oracle"] and left["fixture"]==right["fixture"]
    assert sorted(left["files"].values())==sorted(right["files"].values())
