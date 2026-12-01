"""Cross-backend correctness guard; optional separate, paired SQLite write timings."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"core_nested"))
from harness import BASE, FILLER, FIXTURES, TCL, fresh, product, sha, strict
from time_pairs import environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--time-writes", action="store_true")
    parser.add_argument("--stage-writes", action="store_true")
    args = parser.parse_args()
    out = fresh(args.out)
    base = Path(BASE["binaries"]["sqlite"]["path"])
    if sha(base)!=BASE["binaries"]["sqlite"]["sha256"]:
        raise ValueError("unexpected SQLite reference")
    oracle = json.loads((HERE.parent/"core_nested/results/check/manifest.json").read_text())
    if args.stage_writes:
        with (out/"sqlite-stages.tsv").open("x", buffering=1) as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("pair","route","binary_sha256","stage","ms"))
            routes = (("control",base),("candidate",args.candidate.resolve()))
            hashes = {role:sha(binary) for role,binary in routes}
            for pair in range(1,5):
                for role,binary in routes if pair%2 else reversed(routes):
                    label = f"{pair}-{role}"
                    settings = dict(environment(),EDADB_STAGE_TIMING="1",PERF_MODE="write",INPUT_DEF=str(FILLER),
                                    EDADB_DB_PATH=str(out/(label+".db")),OUTPUT_DEF=str(out/(label+".def")))
                    log = out/(label+".log")
                    FILLER.read_bytes()
                    with log.open("x") as dest:
                        subprocess.run(["taskset","-c","2",binary,"-script",TCL],env=settings,cwd=out,
                                       stdout=dest,stderr=subprocess.STDOUT,check=True,timeout=600)
                    text = log.read_text()
                    details = dict(re.findall(r"^EDADB_DETAIL\twrite\t([^\t]+)\tns\t(\d+)\t1$",text,re.M))
                    for stage in ("adapter.root.Instance","schema.commit","adapter.transaction.commit"):
                        writer.writerow((pair,role,hashes[role],stage,int(details[stage])/1e6))
        return
    if args.time_writes:
        if sha(FILLER)!=oracle["identity"]["inputs"]["filler"]:
            raise ValueError("unexpected filler")
        with (out/"sqlite-writes.tsv").open("x", buffering=1) as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("pair","route","binary_sha256","ms"))
            routes = (("control",base),("candidate",args.candidate.resolve()))
            hashes = {role:sha(binary) for role,binary in routes}
            for pair in range(7):
                for role,binary in routes if pair%2 else reversed(routes):
                    label = f"{pair}-{role}"
                    db = out/(label+".db")
                    ms = product(binary,"write",out,label,FILLER,db)["edadb_write"]
                    with sqlite3.connect(db.as_uri()+"?mode=ro", uri=True) as conn:
                        if conn.execute("select count(*) from iInstSD").fetchone()!=(2604,):
                            raise ValueError(f"incomplete database: {db}")
                    writer.writerow((pair,role,hashes[role],ms))
        return

    def check(item):
        cpu, design = item
        source = FILLER if design=="filler" else args.fixtures/(design+".def")
        if sha(source)!=oracle["identity"]["inputs"][design]:
            raise ValueError(f"input differs from native oracle: {design}")
        folder = out/design
        folder.mkdir()
        for role,binary in (("base",base),("window",args.candidate.resolve())):
            db = folder/(role+".db")
            for phase in ("write","read"):
                product(binary,phase,folder,role+"-"+phase,source,db,cpu=cpu)
            strict(folder/(role+"-read.def"),oracle["result"][design]["strict"]["rel"])
        conn = sqlite3.connect(":memory:")
        for role in ("base","window"):
            conn.execute(f"attach ? as {role}", ((folder/(role+".db")).as_uri()+"?mode=ro",))
            if conn.execute(f"pragma {role}.foreign_key_check").fetchone():
                raise ValueError(f"FK violation: {role}")
        def differences(table,columns):
            quoted = '"'+table.replace('"','""')+'"'
            for lhs,rhs in (("base","window"),("window","base")):
                if conn.execute(f"select {columns} from {lhs}.{quoted} except select {columns} from {rhs}.{quoted} limit 1").fetchone():
                    raise ValueError(f"{design}: {table} differs")
        differences("sqlite_master","type, name, tbl_name, sql")
        tables = [row[0] for row in conn.execute("select name from base.sqlite_master where type='table'")]
        if len(tables)!=41:
            raise ValueError(tables)
        for table in tables:
            differences(table,"rowid,*")
        conn.close()
        return design,len(tables)

    with ThreadPoolExecutor(3) as pool:
        cases = dict(pool.map(check, enumerate(("filler","routed_irt","instance_branches"),16)))
    (out/"check.json").write_text(json.dumps(dict(reference=sha(base), candidate=sha(args.candidate),
            strict_export_fk_schema_and_all_table_rowids=cases),indent=2)+"\n")


if __name__=="__main__":
    main()
