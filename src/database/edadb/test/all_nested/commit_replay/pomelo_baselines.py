"""Three matched product baselines using the packaged Sky130 data and the original Tcl timers."""
from contextlib import closing
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys


ROLES = ("native", "sqlite", "duckdb")
CASES = ("filler", "routed_irt")
ORACLE = dict(filler="b2a8ade6f7e74f620491f56914a34d8fb89dd3efe957e4dc3ec4a42d50104c5e",
              routed_irt="25b0c2d5ec93463ef0c2b935ee86086a2602bd97a666c71843bc6f373dab8960")
SQLITE_DDL = "a1ac53ab4978518e9f0d7ef83144e0e87ccbb4c16bb8f322fb8d87aab6bb105f"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse(log, role, op, diag):
    lines = log.read_text().splitlines()
    prefix = "native_def_" if role == "native" else "edadb_"
    command, = [int(line.split("\t")[2])/1000 for line in lines if line.startswith("EDADB_PERF\t"+prefix+op+"\t")]
    assert command > 0
    if role == "duckdb":
        assert lines.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1")==1
        assert lines.count("BENCH_CHECKPOINT\t1.0 MiB")==1
        if op == "write":
            assert [line.split("\t")[1] for line in lines if line.startswith("BENCH_TXN\t")]==["BEGIN TRANSACTION;","COMMIT;"]
    stages = {tuple(line.split("\t")[index] for index in (0,2)):int(line.split("\t")[4])/1e6
              for line in lines if line.startswith(("EDADB_STAGE\t","EDADB_DETAIL\t"))}
    result = dict(command_ms=command, init_ms=None, create_ms=None, data_ms=None,
                  schema_commit_ms=None, data_commit_ms=None, remainder_ms=None)
    if diag and role != "native":
        schema = stages["EDADB_DETAIL","schema.commit"] if (op,role)==("write","sqlite") else 0.
        commit = stages["EDADB_DETAIL","adapter.transaction.commit"] if op=="write" else 0.
        init = stages["EDADB_STAGE","init"]
        create = stages["EDADB_STAGE","create"]-schema
        data = stages["EDADB_STAGE",op]-commit
        rest = command-init-create-data-schema-commit
        assert min(init,create,data,schema,commit,rest)>=-0.002
        result.update(init_ms=init,create_ms=create,data_ms=data,schema_commit_ms=schema,data_commit_ms=commit,remainder_ms=rest)
    else:
        assert not stages
    return result


def run(pack, add, out):
    base = pack/"src/database/edadb/test/all_nested"
    sys.path[:0] = [str(base),str(base/"product_windows"),str(pack)]
    import bench_barrier
    from pairs import environment, equal_db, sql
    from volumes import monitor
    out.mkdir(mode=0o700)
    cpu = 2
    cpus, coordinator = bench_barrier.allocate(cpu,len(ROLES))
    binaries = {role:(pack/"bin/iEDA" if role=="duckdb" else add/"bin"/role) for role in ROLES}
    expected = ["de00f3c2306292c1a7c557948dcce302d4911c042b5bbb267ffa32683f80edf3",
                "7cb13938db7fb70ef7691f950b865c2aaf2453a4327002eff82d5d6463349a88",
                "9ba41d0dc66b5c8b6eae20a76f0f778d2db771dcea1561cabf3c670bb4bb59f3"]
    assert [sha(binaries[role]) for role in ROLES] == expected
    assert platform.node()=="pomelo"
    os.environ["LD_LIBRARY_PATH"] = str(add/"lib")+":"+str(pack/"lib")
    cli = pack/"bin/duck-sql"
    version = sql(cli,":memory:","SELECT version()")
    assert version == "v1.5.6"
    for source in ("native","database"):
        text = (add/(source+".tcl")).read_text()
        tail = "  }\n  default {"
        assert text.count(tail)==1
        (out/(source+".tcl")).write_text(text.replace(tail,"    def_save -path $::env(OUTPUT_DEF)\n"+tail))
    mount = subprocess.check_output(["findmnt","-n","-o","SOURCE,FSTYPE","-T",out],text=True).strip()
    assert mount == "/dev/nvme0n1p2 ext4"
    meta = dict(host=platform.node(),kernel=platform.release(),mount=mount,cpu=cpu,setup_cpus=cpus,
                binaries={key:sha(value) for key,value in binaries.items()},duckdb=version,sqlite=sql_version(add),
                preload=sha(pack/"lib/checkpoint.so"),duckdb_library=sha(pack/"lib/libduckdb.so"),sqlite_library=sha(add/"lib/libsqlite3.so.0"),
                inputs={case:sha(pack/("def/"+case+".def")) for case in CASES},oracle=ORACLE,
                warmup=1,formal=6,diagnostic=3,script_sha256=sha(Path(__file__)),rounds_verified=0)
    manifest = out/"manifest.json"
    manifest.write_text(json.dumps(meta,indent=2)+"\n")
    orders = list(itertools.permutations(ROLES))
    rows, checks = [], []
    os.sched_setaffinity(0,{coordinator})
    with (out/"background.jsonl").open("x") as bg:
        for block in range(10):
            stage = "warmup" if block==0 else "formal" if block<=6 else "diagnostic"
            bg.write(json.dumps(dict(block=block,load=os.getloadavg(),disk=monitor([out])))+"\n")
            bg.flush()
            for design in CASES[::1 if block%2 else -1]:
                source = pack/("def/"+design+".def")
                folders = {role:out/f"{block}-{design}-{role}" for role in ROLES}
                for folder in folders.values():
                    folder.mkdir()
                index = block-1 if block<=6 else (block-7)*2
                for op in ("write","read"):
                    order = orders[(index+(3 if design=="routed_irt" else 0)+(1 if op=="read" else 0))%6]
                    jobs = []
                    source.read_bytes()
                    if op=="read":
                        for role in ("sqlite","duckdb"):
                            (folders[role]/"design.db").read_bytes()
                    for role,setup in zip(order,cpus):
                        folder = folders[role]
                        env = dict(environment(), APP=str(binaries[role]), DRIVER=str(out/("native.tcl" if role=="native" else "database.tcl")),
                            TMPDIR=str(folder),PERF_MODE=op,INPUT_DEF=str(source),OUTPUT_DEF=str(folder/(op+".def")),
                            EDADB_DB_PATH=str(folder/"design.db"),DESIGN_TCL_SCRIPT_DIR=str(pack/"script"),FOUNDRY_DIR=str(pack/"foundry"),
                            EDADB_STAGE_TIMING="1" if stage=="diagnostic" and role!="native" else "0")
                        if role=="duckdb":
                            env["LD_PRELOAD"] = str(pack/"lib/checkpoint.so")
                        jobs.append((folder,setup,env))
                    observations = bench_barrier.wave(["sh","-c",'exec "$APP" -script "$DRIVER"'],jobs,op,cpu)
                    for pos,(role,obs) in enumerate(zip(order,observations),1):
                        log = folders[role]/(op+".log")
                        metrics = parse(log,role,op,stage=="diagnostic")
                        assert metrics["command_ms"] <= obs["release_to_exit_ms"] + .002
                        rows.append(dict(block=block,stage=stage,design=design,role=role,op=op,position=pos,**metrics,log_sha=sha(log)))
                native = (folders["native"]/"write.def").read_bytes()
                assert hashlib.sha256(native).hexdigest()==ORACLE[design]
                for folder in folders.values():
                    assert (folder/"read.def").read_bytes()==native
                sq = folders["sqlite"]/"design.db"
                with closing(sqlite3.connect(sq.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
                    ddl = list(conn.execute("select type,name,sql from sqlite_master order by type,name"))
                    assert hashlib.sha256(json.dumps(ddl,separators=(",",":")).encode()).hexdigest()==SQLITE_DDL
                    assert conn.execute("pragma quick_check").fetchall()==[("ok",)] and not conn.execute("pragma foreign_key_check").fetchall()
                db = folders["duckdb"]/"design.db"
                for path in (db,sq):
                    assert all(not Path(str(path)+suffix).exists() for suffix in (".wal","-wal","-shm","-journal"))
                ref = pack/("ref/"+design+".db")
                tables = sql(cli,ref,"SELECT table_name FROM duckdb_tables() WHERE NOT internal").splitlines()
                assert len(tables)==15
                equal_db(cli,ref,db,tables)
                checks.append(dict(block=block,design=design,native_def_sha256=ORACLE[design],sqlite_bytes=sq.stat().st_size,
                                   duckdb_bytes=db.stat().st_size,sqlite_tables=sum(row[0]=="table" for row in ddl),duckdb_tables=len(tables)))
            for filename,data in (("samples.tsv",rows),("checks.tsv",checks)):
                with (out/filename).open("w") as stream:
                    writer = csv.DictWriter(stream,data[0],delimiter="\t",lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
            meta["rounds_verified"] = block+1
            manifest.write_text(json.dumps(meta,indent=2)+"\n")
            print(f"round {block}: {stage}, both inputs passed",flush=True)


def sql_version(add):
    import ctypes
    lib = ctypes.CDLL(str(add/"lib/libsqlite3.so.0"))
    lib.sqlite3_libversion.restype = ctypes.c_char_p
    return lib.sqlite3_libversion().decode()


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
