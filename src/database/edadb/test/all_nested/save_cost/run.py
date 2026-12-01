"""New-file saves on a serialized measurement core; one warmup is excluded per arm."""
import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"product_windows"))
from pairs import ROOT, DESIGN, bench_barrier, environment, equal_db, metric, sha, sql


def one(items):
    item, = items
    return item


def tiny_input(source):
    text = source.read_text()
    header = text[:text.index("ROW ")]
    component = re.search(r"^COMPONENTS \d+ ;\n(\s*-.*?;)", text, flags=re.M|re.S)[1]
    row = one(line for line in text.splitlines() if line.startswith("ROW ROW_0 "))
    return header+row+"\nCOMPONENTS 1 ;\n"+component+"\nEND COMPONENTS\nEND DESIGN\n"


def io(log):
    entries = [s.split("\t")[1:] for s in log.splitlines() if s.startswith("SAVE_IO\t")]
    source = one(s.split("\t") for s in log.splitlines() if s.startswith("INIT_SOURCE\t"))
    windows = {}
    for stage in ("command","init","adapter.transaction.commit"):
        edges = [(int(start),int(value)) for call,name,tid,start,end,value in entries if call=="boundary" and name==stage]
        assert [enter for _,enter in edges]==[1,0], (stage,edges)
        windows[stage.split(".")[-1]] = (edges[0][0],edges[1][0])
    closings = [s.split("\t") for s in log.splitlines() if s.startswith("COST_CLOSE\t")]
    db = one((int(start),int(end)) for _,name,start,end in closings if name=="DuckDB")
    last_conn = max((int(start),int(end)) for _,name,start,end in closings if name=="Connection" and int(end)<=db[0])
    windows["close"] = (last_conn[0],db[1])
    assert windows["command"][0]<=windows["init"][0]<windows["init"][1]<=windows["commit"][0]<windows["commit"][1]<=last_conn[0]<db[1]<=windows["command"][1], windows
    events=[]
    for call,name,tid,start,end,value in entries:
        if call=="boundary": continue
        begin,finish,result=int(start),int(end),int(value)
        assert result>=0 and finish>=begin and windows["command"][0]<=begin<=finish<=windows["command"][1]
        stage=next((key for key in ("init","commit","close") if windows[key][0]<=begin<=finish<=windows[key][1]),"other")
        events.append([stage,name,call,tid,begin,finish,result])
    assert any(e[2]=="fsync" for e in events) and any(e[2]=="pwrite" for e in events)
    calls = {name:(int(end)-int(start))/1e6 for _,name,start,end in
             (s.split("\t") for s in log.splitlines() if s.startswith("INIT_CALL\t"))}
    assert set(calls)=={"open","connection","set","verify"}
    return events,calls,(windows["close"][1]-windows["close"][0])/1e6,source[-1]


def reopen(freeze,base,work):
    from concurrent.futures import ThreadPoolExecutor
    out=work/"reopen"
    out.mkdir()
    env=dict(environment(),EDADB_DUCKDB_THREADS="1")
    script='source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {puts $f}\n'
    lefs=subprocess.check_output(["tclsh"],input=script,text=True,env=env).splitlines()
    def check(spec):
        case,arm=spec
        job=out/f"{case}-{arm}"
        job.mkdir()
        oracle=freeze/"duckdb-roundtrip"/case
        db=work/"formal"/f"6-{case}-{arm}"/"design.db"
        product=(base/"release" if arm=="late" else work/"early")/"graph"
        source=DESIGN/"result"/("iPL_filler_result.def" if case=="filler" else "iRT_result.def")
        export=job/"export.def"
        log=subprocess.check_output([product,db,source,export,*lefs],env=env,cwd=job,text=True,stderr=subprocess.STDOUT)
        (job/"read.log").write_text(log)
        trace=lambda value:[line for line in value.splitlines() if line.startswith(("BACKLINK\t","VIRTUAL\t"))]
        traces=trace(log)
        assert traces and traces==trace((oracle/"native.log").read_text()) and "GRAPH PASS" in log
        assert sha(export)==sha(oracle/"native.def")
        return job.name,dict(graph_records=len(traces),export_sha256=sha(export),graph_binary_sha256=sha(product))
    with ThreadPoolExecutor(4) as pool:
        results=dict(pool.map(check,[(case,arm) for case in ("filler","routed_irt") for arm in ("late","early")]))
    (out/"checks.json").write_text(json.dumps(results,indent=2)+"\n")
    print("PASS: 4 independent product reopens, native DEF and iDB backlinks")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("freeze","base","work"):
        parser.add_argument(name,type=lambda arg:Path(arg).resolve())
    parser.add_argument("mode",choices=("formal","diagnostic","reopen"))
    args=parser.parse_args()
    freeze,base,work=args.freeze,args.base,args.work
    if args.mode=="reopen":
        return reopen(freeze,base,work)
    diag=args.mode=="diagnostic"
    folder=work/args.mode
    folder.mkdir()
    lock=open("/tmp/all-nested-snapshot.lock","a")
    fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    cli=freeze/"duck-sql"
    driver=folder/"driver.tcl"
    original=(ROOT/"scripts/edadb/performance/benchmark.tcl").read_text()
    needle="    time_command edadb_write"
    assert original.count(needle)==1
    driver.write_text(original.replace(needle,
        '    set ready [open /dev/fd/$::env(PAIRS_READY_FD) w]\n    puts -nonewline $ready R\n    close $ready\n'
        '    if {[gets stdin] ne "GO"} {error "missing GO"}\n'+needle))
    env=environment()
    env.update(PERF_MODE="write",EDADB_DUCKDB_THREADS="1",DRIVER=str(driver),LD_PRELOAD=str(base/"checkpoint.so"))
    if diag: env["LD_PRELOAD"]=":".join(map(str,(work/"init.so",work/"io.so",base/"checkpoint.so")))
    binaries={"late":base/"release/iEDA","early":work/"early/iEDA"}
    seeds={name:freeze/"duckdb-roundtrip"/name/"design.db" for name in ("filler","routed_irt")}
    sources={name:DESIGN/"result"/filename for name,filename in (("filler","iPL_filler_result.def"),("routed_irt","iRT_result.def"))}
    if diag:
        tiny=folder/"small.def"
        tiny.write_text(tiny_input(sources["filler"]))
        sources["small"]=tiny
    tables=sql(cli,seeds["filler"],"SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()
    assert len(tables)==15
    controls=json.loads((base/"release/build.json").read_text())["sources"]
    candidates=json.loads((work/"early/build.json").read_text())["sources"]
    delta=[key for key in controls.keys()|candidates.keys() if controls.get(key)!=candidates.get(key)]
    assert delta==["src/database/edadb/core/include/edadb/backend/duckdb/DbManager4Duckdb.h"],delta
    manifest=dict(cpu=2,threads=1,checkpoint_mib=1,warmups=1,rounds=(3 if diag else 6),
                  binary_sha256={k:sha(v) for k,v in binaries.items()},inputs={k:sha(v) for k,v in sources.items()},
                  header_sha256={"late":controls[delta[0]],"early":candidates[delta[0]]},
                  driver_sha256=sha(driver),probe_sha256={Path(p).name:sha(Path(p)) for p in env["LD_PRELOAD"].split(":")},
                  filesystem=subprocess.check_output(["stat","-f","-c","%T",folder],text=True).strip())
    (folder/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    labels=["round","case","arm","init_ms","create_ms","data_ms","commit_ms","command_ms","exit_ms","db_bytes","log_sha256"]
    if diag: labels.extend(["open_ms","connection_ms","set_ms","verify_ms","close_ms"])
    schedule=[(name,arm) for name in sources for arm in binaries]
    cpus,coordinator=bench_barrier.allocate(2,len(schedule))
    os.sched_setaffinity(0,{coordinator})
    with (folder/"samples.tsv").open("x") as sample_file,(folder/"events.tsv").open("x") as event_file:
        samples=csv.writer(sample_file,delimiter="\t",lineterminator="\n")
        events=csv.writer(event_file,delimiter="\t",lineterminator="\n")
        samples.writerow(labels)
        events.writerow("round case arm stage file call tid start_ns end_ns returned".split())
        for block in range(manifest["rounds"]+1):
            cases=list(sources)
            shift=block%len(cases)
            cases=cases[shift:]+cases[:shift]
            order=[(case,arm) for case in cases for arm in (list(binaries) if (block+list(sources).index(case))%2==0 else list(reversed(binaries)))]
            jobs=[]
            for index,(case,arm) in enumerate(order):
                job=folder/f"{block}-{case}-{arm}"
                job.mkdir()
                jobs.append((job,cpus[index],dict(env,PRODUCT=str(binaries[arm]),INPUT_DEF=str(sources[case]),EDADB_DB_PATH=str(job/"design.db"))))
            observed=bench_barrier.wave(["sh","-c",'exec "$PRODUCT" -script "$DRIVER"'],jobs,"command",2)
            for (case,arm),(job,_,_),obs in zip(order,jobs,observed):
                path=job/"command.log"
                log=path.read_text()
                assert [s for s in log.splitlines() if s.startswith("BENCH_TXN")]==["BENCH_TXN\tBEGIN TRANSACTION;","BENCH_TXN\tCOMMIT;"]
                assert log.count("BENCH_CHECKPOINT\t1.0 MiB")==log.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1")==1
                db=job/"design.db"
                assert db.is_file() and not Path(str(db)+".wal").exists()
                if case not in seeds:
                    assert case=="small"
                    assert sql(cli,db,"SELECT count(*) FROM iInstSD")=="1" and sql(cli,db,"SELECT count(*) FROM iNetSD")=="0"
                    assert sql(cli,db,"SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()==tables
                    catalog="SELECT sql FROM duckdb_tables() WHERE NOT internal ORDER BY table_name"
                    assert sql(cli,db,catalog)==sql(cli,seeds["filler"],catalog)
                    seeds[case]=db
                if db!=seeds[case]: equal_db(cli,seeds[case],db,tables)
                init,create,data=(metric(log,"EDADB_STAGE",name) for name in ("init","create","write"))
                commit=metric(log,"EDADB_DETAIL","adapter.transaction.commit")
                command=int(one(s.split("\t")[2] for s in log.splitlines() if s.startswith("EDADB_PERF\tedadb_write\t")))/1000
                row=[block,case,arm,init,create,round(data-commit,6),commit,command,round(obs["release_to_exit_ms"],6),db.stat().st_size,sha(path)]
                if diag:
                    trace,calls,close,null_config=io(log)
                    assert int(null_config)==(arm=="late")
                    for event in trace: events.writerow([block,case,arm,*event])
                    row.extend([*(calls[k] for k in ("open","connection","set","verify")),close])
                samples.writerow(row)
            sample_file.flush(); event_file.flush()
            print(args.mode,block,"verified",flush=True)
    if diag:
        exports=[]
        for mode in ("native","read"):
            export=folder/(mode+".def")
            with (folder/(mode+".log")).open("x") as stream:
                subprocess.run([binaries["late"],"-script",ROOT/"scripts/edadb/performance/benchmark.tcl"],cwd=folder,
                    env=dict(environment(),PERF_MODE=mode,INPUT_DEF=str(sources["small"]),OUTPUT_DEF=str(export),EDADB_DB_PATH=str(seeds["small"])),
                    stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=180)
            exports.append(sha(export))
        assert exports[0]==exports[1]
        manifest["small_native_and_reopen_def_sha256"]=exports[0]
        (folder/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")


if __name__=="__main__":
    main()
