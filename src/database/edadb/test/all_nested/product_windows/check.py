"""Post-measurement product gates: count real flushes, fail after real batches and compare reopens."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys

from pairs import DESIGN, HERE, environment, equal_db, sha, sql


def main():
    freeze, work, output = (Path(arg).resolve() for arg in sys.argv[1:])
    output.mkdir(parents=True, exist_ok=False)
    base = environment()
    script = HERE.parents[1]/"pin_batch/check.tcl"
    lefs = subprocess.check_output(["tclsh"], input='source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\n'
        'puts $TECH_LEF_PATH\nforeach f $LEF_PATH {puts $f}\n', text=True, env=base).splitlines()
    cli = freeze/"duck-sql"
    oracle = {}
    for design,filename in (("filler","iPL_filler_result.def"),("routed_irt","iRT_result.def")):
        source = DESIGN/"result"/filename
        seed = freeze/"duckdb-roundtrip"/design/"design.db"
        tables = sql(cli, seed, "SELECT table_name FROM duckdb_tables() WHERE NOT internal").splitlines()
        def job(arm):
            folder = output/f"{design}-{arm}"
            folder.mkdir()
            reference = folder/"reference.db"
            shutil.copyfile(seed, reference)
            db = folder/"candidate.db"
            def run(name, cmd, env, success=True):
                result = subprocess.run(cmd, cwd=folder, env=env, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, timeout=300)
                (folder/(name+".log")).write_text(result.stdout)
                if (result.returncode == 0) != success:
                    raise ValueError(f"{folder}/{name} returned {result.returncode}")
                return result.stdout
            if arm == "cache":
                log = run("graph", [work/"trial/graph", reference, source, folder/"export.def", *lefs], dict(base,PW_CACHE="1"))
                trace = lambda text: [line for line in text.splitlines() if line.startswith(("BACKLINK\t","VIRTUAL\t"))]
                graph = trace(seed.with_name("native.log").read_text())
                if not graph or trace(log) != graph or "GRAPH PASS" not in log or sha(folder/"export.def") != sha(seed.with_name("native.def")):
                    raise ValueError("cache graph")
                return dict(graph=len(graph), def_sha=sha(folder/"export.def"))
            cmd = [(freeze/"full-duckdb/bin/iEDA") if arm=="old" else work/"release/iEDA","-script",script]
            normal = dict(base, INPUT_DEF=str(source), EDADB_DB_PATH=str(db), PB_MODE="write",
                          LD_PRELOAD=str(work/"fault.so"))
            def flushes(log):
                return [line.split("\t")[1:] for line in log.splitlines() if line.startswith("PW_FLUSH\t")]
            failure = arm in ("iInstSD","iNetSD")
            if failure:
                failed = run("injected",cmd,dict(normal,PW_FAIL_TABLE=arm),False)
                prefix = flushes(failed)
                if (sum(name==arm for name,_ in prefix)!=2 or prefix[-1][0]!=arm or "PW failure after second successful flush" not in failed
                    or "\tadapter.transaction.rollback\tns\t" not in failed or "PB_OK" in failed or Path(str(db)+".wal").exists()):
                    raise ValueError("injection did not hit intended boundary")
                if db.exists() and sql(cli,db,"SELECT count(*) FROM duckdb_tables() WHERE NOT internal") != "0":
                    raise ValueError("partially committed snapshot")
                db = folder/"retry.db"
                normal["EDADB_DB_PATH"] = str(db)
            log = run("write",cmd,normal)
            if "PB_OK" not in log: raise ValueError("missing completion")
            equal_db(cli,reference,db,tables)
            batches = flushes(log)
            if failure and batches[:len(prefix)] != prefix:
                raise ValueError("failed prefix differs from retry")
            return dict(failure_rolled_back_and_retried=failure,
                        schedules={name:[int(rows) for table,rows in batches if table==name] for name in ("iInstSD","iNetSD","iPinSD")})
        arms = ("old","new","cache","iInstSD","iNetSD")
        with ThreadPoolExecutor(len(arms)) as pool:
            data = dict(zip(arms,pool.map(job,arms)))
        old,new = (data[arm]["schedules"] for arm in ("old","new"))
        if (old["iPinSD"] != new["iPinSD"] or not all(len(new[t])<len(old[t]) and sum(old[t])==sum(new[t])
                                                      for t in ("iInstSD","iNetSD"))):
            raise ValueError("unexpected window contrast")
        oracle[design] = data
        print(design, "passed all graph/rollback/SQL checks",flush=True)
    (output/"checks.json").write_text(json.dumps(oracle,indent=2)+"\n")


if __name__=="__main__":
    main()
