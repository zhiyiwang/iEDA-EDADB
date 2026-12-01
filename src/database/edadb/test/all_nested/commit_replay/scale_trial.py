"""Fresh files, matched binary hashes, four balanced routes on the tiled DEF."""
from contextlib import closing
import csv
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from pomelo_baselines import parse, sha, SQLITE_DDL

ROLES = ("native","sqlite","auto","no_fsst")


def write_rows(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, rows[0], delimiter="\t",lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(pack,add,drivers,codec,work):
    from bench_barrier import allocate, wave
    from pairs import environment, equal_db, sql
    from volumes import monitor
    out=work/"run"
    out.mkdir()
    fixture=json.loads((work/"fixture.json").read_text())
    design=work/"gcd_x16.def"
    assert fixture["input_sha256"]==sha(design)
    oracle=(work/"oracle.sha").read_text().split()[0]
    os.environ["LD_LIBRARY_PATH"]=f"{add}/lib:{pack}/lib"
    cli=pack/"bin/duck-sql"
    binaries=dict(native=add/"bin/native",sqlite=add/"bin/sqlite",auto=pack/"bin/iEDA",no_fsst=pack/"bin/iEDA")
    assert sql(cli,":memory:","select version()")=="v1.5.6"
    cpus,coord=allocate(2,4)
    os.sched_setaffinity(0,{coord})
    files=list(binaries.values())+[codec,pack/"lib/libduckdb.so",pack/"lib/checkpoint.so",add/"lib/libsqlite3.so.0",
                                    drivers/"native.tcl",drivers/"database.tcl"]
    meta=dict(host=os.uname().nodename,kernel=os.uname().release,cpu=2,setup_cpus=cpus,fixture=fixture,oracle=oracle,
        files={str(file):sha(file) for file in files},
        mount=subprocess.check_output(["findmnt","-n","-o","SOURCE,FSTYPE","-T",out],text=True).strip())
    assert [sha(binaries[name]) for name in ROLES[:3]]==[
        "de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3",
        "7cb13938db7fb70ef7691f950b865c2aaf2453a4327002eff82d5d6463349a88",
        "9ba41d0dc66b5c8b6eae20a76f0f778d2db771dcea1561cabf3c670bb4bb59f3"]
    samples,checks=[],[]
    for block in range(8):
        stage="warmup" if not block else "formal" if block<=4 else "diagnostic"
        folders={role:out/f"{block}-{role}" for role in ROLES}
        for folder in folders.values():
            folder.mkdir()
        with (out/"background.jsonl").open("a") as stream:
            print(json.dumps(dict(block=block,load=os.getloadavg(),disk=monitor([out]))),file=stream)
        for op in ("write","read"):
            jobs=[]
            order=[ROLES[(idx+block+(2 if op=="read" else 0))%4] for idx in (0,1,3,2)]
            design.read_bytes()
            for cpu,role in zip(cpus,order):
                folder=folders[role]
                if op=="read" and role!="native":
                    (folder/"design.db").read_bytes()
                env=dict(environment(),DESIGN_TCL_SCRIPT_DIR=str(pack/"script"),FOUNDRY_DIR=str(pack/"foundry"),
                    TMPDIR=str(folder),PERF_MODE=op,INPUT_DEF=str(design),OUTPUT_DEF=str(folder/(op+".def")),
                    EDADB_DB_PATH=str(folder/"design.db"),APP=str(binaries[role]),
                    DRIVER=str(drivers/("native.tcl" if role=="native" else "database.tcl")),
                    EDADB_STAGE_TIMING="1" if stage=="diagnostic" and role!="native" else "0")
                if role in ("auto","no_fsst"):
                    env["LD_PRELOAD"]=str(codec if op=="write" else pack/"lib/checkpoint.so")
                    if op=="write":
                        env["BENCH_FORCE_COMPRESSION"]=role
                jobs.append((folder,cpu,env))
            seen=wave(["sh","-c",'exec "$APP" -script "$DRIVER"'],jobs,op,2)
            for pos,(role,record) in enumerate(zip(order,seen)):
                log=folders[role]/(op+".log")
                if op=="write" and role in ("auto","no_fsst"):
                    assert log.read_text().splitlines().count("BENCH_CODEC\t"+role)==1
                metrics=parse(log,"duckdb" if role in ("auto","no_fsst") else role,op,stage=="diagnostic")
                samples.append(dict(block=block,stage=stage,role=role,op=op,position=pos+1,**metrics,
                    peak_kib=record["peak_rss_kib"],log_sha=sha(log)))
        assert sha(folders["native"]/"write.def")==oracle
        for folder in folders.values():
            assert sha(folder/"read.def")==oracle,(folder,sha(folder/"read.def"),oracle)
        sqlite_path=folders["sqlite"]/"design.db"
        with closing(sqlite3.connect(sqlite_path.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
            import hashlib
            ddl=list(conn.execute("select type,name,sql from sqlite_master order by type,name"))
            assert hashlib.sha256(json.dumps(ddl,separators=(",",":")).encode()).hexdigest()==SQLITE_DDL
            assert conn.execute("pragma quick_check").fetchall()==[("ok",)] and not conn.execute("pragma foreign_key_check").fetchall()
        auto,disabled=(folders[role]/"design.db" for role in ROLES[2:])
        tables=sql(cli,auto,"select table_name from duckdb_tables() where not internal order by 1").splitlines()
        assert len(tables)==15
        for db in (auto,disabled,sqlite_path):
            assert not any(Path(str(db)+suf).exists() for suf in (".wal","-wal","-journal"))
        equal_db(cli,auto,disabled,tables)
        def info(db):
            query=" union all ".join(f"select '{table}' tbl,* from pragma_storage_info('{table}')" for table in tables)
            return sql(cli,db,f"select tbl||'.'||column_name||':'||column_path from ({query}) where compression='FSST' order by 1").splitlines()
        actual=info(auto)
        assert not info(disabled)
        checks.append(dict(block=block,oracle=oracle,sqlite_bytes=sqlite_path.stat().st_size,auto_bytes=auto.stat().st_size,
                           no_fsst_bytes=disabled.stat().st_size,def_bytes=(folders["native"]/"write.def").stat().st_size,
                           fsst_segments=len(actual),fsst_fields=";".join(actual)))
        write_rows(out/"samples.tsv",samples)
        write_rows(out/"checks.tsv",checks)
        meta["verified_rounds"]=block+1
        (out/"manifest.json").write_text(json.dumps(meta,indent=2)+"\n")
        print(f"{meta['host']} block {block}: {stage} passed",flush=True)


if __name__=="__main__":
    paths=[Path(arg).resolve() for arg in sys.argv[1:]]
    base=paths[0]/"src/database/edadb/test/all_nested"
    sys.path[:0]=[str(base),str(base/"product_windows"),str(paths[0])]
    run(*paths)
