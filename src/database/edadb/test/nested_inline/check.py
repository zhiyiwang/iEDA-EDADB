"""Untimed Net-only versus Net+Pin gate. Use --prepare before the new binary exists."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0,str(HERE.parent))
from pin_batch import check_product as pin
from core_relational.build import ROOT
from check_sql import audit

CONTROL = pin.CANDIDATE
PREVIOUS = Path("/tmp/start-one-check-final/manifest.json")
PREVIOUS_SHA = "f8db334849656f3915173086117d76e3a1bb7ee7e8d2dd6dd9cbca7f27d747f2"
GRAPH_SOURCE = HERE.parent/"ordered_paths/graph.cpp"
NET_PIN = "iNetSD,iPinSD"
REPEAT_CASES = ("design_fields","design_fallback","die_polygon","multi-rect")
SESSION = "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1"


def inputs(args, report):
    report["reference_gate"] = pin.fingerprint(PREVIOUS,PREVIOUS_SHA)
    old = json.loads(PREVIOUS.read_bytes())
    pin.require(old["status"] == "PASS" and len(old["cases"]) == 16, "Incomplete Net-only reference gate")
    report["control_sha256"] = pin.fingerprint(args.control,old["control_sha256"])["sha256"]
    report["control_build"] = pin.locked(old["control_build"])
    args.cli = Path(pin.locked(old["cli"])["path"])
    report["control_graph"] = pin.locked(old["graph"])
    args.control_graph = Path(report["control_graph"]["path"])
    report["pin_gate"] = pin.locked(old["pin_gate"])
    source_gate = json.loads(Path(report["pin_gate"]["path"]).read_bytes())
    for row in source_gate["identity"]["drivers_lefs"] + source_gate["identity"]["scripts"]:
        pin.locked(row)
    args.lefs = pin.lefs()
    pin.require(set(args.lefs) == {Path(row["path"]) for row in source_gate["identity"]["drivers_lefs"]
                if Path(row["path"]).suffix in (".lef",".tlef")}, "Different LEFs")
    for name,row in old["cases"].items():
        pin.require(row["default_database"] == source_gate["cases"][name]["database"], f"Wrong legacy Pin DB: {name}")
        for field in ("source","native_def","default_database"):
            pin.locked(row[field])
    report["scripts"] = [pin.fingerprint(file) for file in (Path(__file__).resolve(),HERE/"check_sql.py",HERE/"check_fault.cpp",GRAPH_SOURCE)]
    return old


def check_env():
    env = pin.clean_env()
    env.pop("NI_FAIL_PIN_FLUSH",None)
    env.pop("EDADB_STAGE_TIMING",None)
    return env


def exit_receipt(log, code, lines, **details):
    receipt = dict(process_exit=code,signal=signal.Signals(-code).name if code < 0 else None,
                   session_markers=lines.count(SESSION),log=pin.fingerprint(log),**details)
    pin.save(log.with_suffix(".exit.json"),receipt)
    return f"exit={code} signal={receipt['signal']} {details}: {log}"


def product(args, folder, label, mode, source, db, cpu, *, selector=None, probe=False, fault=None):
    env = check_env()
    env.update(PB_MODE=mode,INPUT_DEF=str(source),EDADB_DB_PATH=str(db),
               OUTPUT_DEF=str(folder/(label+".def")))
    if mode == "write":
        pin.require(not db.exists() and selector, f"Expected fresh DB and explicit selector: {db}")
        env["EDADB_DUCKDB_NESTED_ROOT"] = selector
    if probe or fault:
        env["LD_PRELOAD"] = str(args.probe)
    if fault:
        env["NI_FAIL_PIN_FLUSH"] = str(fault)
    log = folder/(label+".log")
    with log.open("x") as stream:
        code = subprocess.run(["taskset","-c",str(cpu),args.candidate,"-script",pin.HERE/"check.tcl"],
                              env=env,cwd=folder,stdout=stream,stderr=subprocess.STDOUT,timeout=600).returncode
    lines = log.read_text(errors="replace").splitlines()
    tcl_ok = lines.count("PB_OK")
    flushed = [line.split("\t")[1:] for line in lines if line.startswith("NI_FLUSH\t")]
    info = exit_receipt(log,code,lines,tcl_ok=tcl_ok,after_flush_injection=fault,
                        last_observed_flush=flushed[-1] if flushed else None)
    if fault:
        pin.require(code > 0 and not tcl_ok and flushed and flushed[-1][0] == pin.ROOT
                    and any("NI injected after successful nested Pin root flush" in line for line in lines)
                    and re.search(r'while executing\s+"edadb_write -edadb_db_path',"\n".join(lines)), "Wrong fault: "+info)
    else:
        pin.require(code == 0 and tcl_ok == 1, "Product "+info)
    pin.require(lines.count(SESSION) == 1,f"Missing/duplicate post-open DuckDB session threads=1: {info}")
    return code


def private_copy(row, folder, name="net-only.db"):
    path = Path(pin.locked(row)["path"])
    pin.require(not Path(str(path)+".wal").exists(), f"Unpinned WAL at {path}")
    target = folder/name
    shutil.copyfile(path,target)
    pin.fingerprint(target,row["sha256"])
    return target


def prepare_tools(out):
    subprocess.run(["g++-10","-std=c++17","-O1","-shared","-fPIC","-I"+str(pin.DUCK),
                    HERE/"check_fault.cpp","-ldl","-o",out/"fault.so"],check=True)
    return dict(fault_probe=pin.fingerprint(out/"fault.so"))


def release(args, old):
    path = args.candidate.parent/"build.json"
    build = json.loads(path.read_bytes())
    binary = pin.fingerprint(args.candidate,args.candidate_sha256 or build["binary_sha256"])
    pin.require(build["engine"] == "duckdb" and binary["sha256"] == build["binary_sha256"] != old["candidate_sha256"]
                and build["pin_reference_sha256"] == old["control_sha256"], "Wrong candidate or antecedent Pin SHA")
    return binary,pin.fingerprint(path),build


def release_graph(args, build):
    pin.fingerprint(GRAPH_SOURCE,build["sources"][str(GRAPH_SOURCE.relative_to(ROOT))])
    for name,digest in build["private_archives"].items():
        lib = args.candidate.parent/name
        pin.fingerprint(lib,digest)
        pin.require(all(str(lib) in build[key] for key in ("link_command","graph_link_command")),
                    f"Graph and product must use the same {lib}")
    return pin.fingerprint(args.candidate.parent/"graph",build["graph_sha256"])


def graph(args, folder, label, source, db, cpu, *, seed=None, multi=False, selector=None, binary=None):
    env = check_env()
    if multi:
        env["PATHS_MULTI_RECT"] = "1"
    if seed:
        pin.require(not seed.exists() and selector, f"Graph seed must be fresh: {seed}")
        env.update(PATHS_SEED_DB=str(seed),EDADB_DUCKDB_NESTED_ROOT=selector)
    log, export = folder/(label+".log"), folder/(label+".def")
    with log.open("x") as stream:
        code = subprocess.run(["taskset","-c",str(cpu),binary or args.graph,db,source,export,*args.lefs],cwd=folder,env=env,
                              stdout=stream,stderr=subprocess.STDOUT,timeout=600).returncode
    lines = log.read_bytes().splitlines()
    info = exit_receipt(log,code,[line.decode(errors="replace") for line in lines],graph_ok=lines.count(b"GRAPH PASS"))
    pin.require(code == 0, "Graph "+info)
    trace = [line for line in lines if line.startswith((b"BACKLINK\t",b"VIRTUAL\t"))]
    require_live = sum(line.startswith(b"BACKLINK\t") for line in trace)
    pin.require(lines.count(b"GRAPH PASS")==1 and require_live, f"Missing live graph: {log}")
    return dict(backlinks=require_live,virtual=len(trace)-require_live,export_sha256=pin.fingerprint(export)["sha256"],
                trace_sha256=hashlib.sha256(b"\n".join(trace)+b"\n").hexdigest())


def check_case(args, folder, row, cpu, result):
    source = Path(row["source"]["path"])
    expected = row["native_def"]["sha256"]
    old = private_copy(row["default_database"],folder)
    new = folder/"net-pin.db"
    result.update(source=row["source"],native_def=row["native_def"],reference_database=row["default_database"])
    product(args,folder,"read-net-only","read",source,old,cpu)
    result["read_net_only"] = pin.fingerprint(folder/"read-net-only.def",expected)
    same = folder/"fresh-net-only.db"
    product(args,folder,"write-net-only","write",source,same,cpu,selector=pin.NET)
    result["fresh_net_only"] = {}
    pin.audit_pair(args,cpu,old,same,result["fresh_net_only"])
    product(args,folder,"write","write",source,new,cpu,selector=args.selector)
    product(args,folder,"ordered","read",source,new,cpu)
    result.update(ordered_def=pin.fingerprint(folder/"ordered.def",expected),database=pin.fingerprint(new))
    audit(args.cli,cpu,same,new,result)
    result["graph"] = graph(args,folder,"graph",source,new,cpu)
    pin.require(result["graph"] == row["graph"], f"Live graph differs: {folder.name}")


def empty_port_source(seed, source):
    text = seed.read_text()
    name = "ni_pin_without_geometry"
    pin.require(name not in text,"Unexpected fixture name collision")
    for section, entry in (("PINS",f"- {name} + NET {name} + DIRECTION INPUT + USE SIGNAL ;"),
                           ("NETS",f"- {name} ( PIN {name} ) + USE SIGNAL ;")):
        count = pin.def_count(seed,section)
        text, matches = re.subn(rf"^{section}\s+{count}\s*;",f"{section} {count+1} ;",text,flags=re.M)
        pin.require(matches == 1 and text.count("END "+section)==1, f"Invalid fixture section: {section}")
        text = text.replace("END "+section,entry+"\nEND "+section)
    source.write_text(text)


def multi_rect(args,folder,row,cpu,result):
    source = folder/"empty-ports.def"
    empty_port_source(Path(row["source"]["path"]),source)
    result["source"] = pin.fingerprint(source)
    old, new = folder/"net-only.db",folder/"net-pin.db"
    native = graph(args,folder,"native-old",source,"native",cpu,seed=old,multi=True,selector=pin.NET,binary=args.control_graph)
    result["native"] = graph(args,folder,"native-new",source,"native",cpu,seed=new,multi=True,selector=args.selector)
    result["restored"] = graph(args,folder,"restored",source,new,cpu,multi=True)
    pin.require(native == result["native"] == result["restored"], "Multi-rect native/restored graph mismatch")
    product(args,folder,"ordered","read",source,new,cpu)
    result["ordered_def"] = pin.fingerprint(folder/"ordered.def",native["export_sha256"])
    audit(args.cli,cpu,old,new,result)
    pin.require(result["list_stats"][pin.RECT]["max_per_parent"] >= 2 and result["list_stats"][pin.PORT]["empty_lists"] >= 1,
                "Missing multi-rect or non-null empty Port list coverage")


def rollback(args,folder,row,cpu,result):
    source = Path(pin.locked(row["source"])["path"])
    expected = pin.locked(row["native_def"])["sha256"]
    old = private_copy(row["default_database"],folder)
    trial = 2 if folder.name == "second-batch" else 1
    failed, retry = folder/"failed.db",folder/"retry.db"
    result["source"] = row["source"]
    result["exit_code"] = product(args,folder,"fault","write",source,failed,cpu,selector=args.selector,fault=trial)
    trace = pin.events(folder/"fault.log","NI_FLUSH")
    first = next(index for index,(table,_) in enumerate(trace) if table == pin.ROOT)
    instances = sum(count for table,count in trace[:first] if table == pin.INSTANCE)
    completed = [count for table,count in trace[first:] if table == pin.ROOT]
    pin.require(instances == pin.def_count(source,"COMPONENTS") > 0 and len(completed) == len(trace[first:]) == trial,
                f"Fault not at the intended Pin batch: {folder}")
    result.update(prior_instance_rows=instances,completed_pin_flushes=completed)
    audit(args.cli,cpu,old,failed,result,empty=True)
    recovered = result["fresh_path_retry"] = {}
    product(args,folder,"retry-write","write",source,retry,cpu,selector=args.selector,probe=True)
    good_trace = pin.events(folder/"retry-write.log","NI_FLUSH")
    batches = [count for table,count in good_trace if table == pin.ROOT]
    pin.require(trace == good_trace[:len(trace)] and sum(batches) == pin.def_count(source,"PINS")
                and not any(table in pin.PATHS[1:] for table,_ in good_trace), "Incorrect nested Pin flush sequence")
    recovered["pin_flushes"] = batches
    product(args,folder,"retry-read","read",source,retry,cpu)
    recovered["ordered_def"] = pin.fingerprint(folder/"retry-read.def",expected)
    audit(args.cli,cpu,old,retry,recovered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate",type=Path,default=Path("/tmp/nested-inline-duck-v2/iEDA"))
    parser.add_argument("--control",type=Path,default=CONTROL)
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--selector",default=NET_PIN)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--prepare",action="store_true")
    parser.add_argument("--jobs",type=int,choices=range(1,9),default=8)
    parser.add_argument("--repeats",type=int,choices=range(1,33),default=4,
                        help="additional independent full runs per previously failing fixture")
    args = parser.parse_args()
    args.candidate,args.control = args.candidate.resolve(),args.control.resolve()
    out = (args.out or Path("/tmp/nested-inline-check-"+("prep" if args.prepare else "v2"))).resolve()
    pin.require(Path("/tmp") in out.parents and set(args.selector.split(",")) == {pin.ROOT,pin.NET},"Invalid output or roots")
    out.mkdir()
    manifest = out/"manifest.json"
    report = dict(phase="preflight" if args.prepare else "check",status="RUNNING",selector=args.selector,
                  cases={},rollback={},extra={},stress={},jobs=args.jobs,read_mode="ordered",session_threads=1,
                  session_threads_setting="post-open",stress_repeats_per_case=args.repeats,
                  diff_columns=["control_rows","candidate_rows","control_except_all_candidate","candidate_except_all_control"])
    try:
        old = inputs(args,report)
        report["tools"] = prepare_tools(out)
        if args.prepare:
            report["status"] = "PREPARED"
            return
        report["candidate"],report["candidate_build"],build = release(args,old)
        report["candidate_sha256"] = report["candidate"]["sha256"]
        args.probe = out/"fault.so"
        report["graph_binary"] = release_graph(args,build)
        args.graph = Path(report["graph_binary"]["path"])
        pin.save(manifest,report)
        cpus = sorted(os.sched_getaffinity(0))
        work = [("rollback","first-batch",rollback,old["rollback"]["fault-first-child"]),
                ("rollback","second-batch",rollback,old["rollback"]["fault-second-batch"]),
                ("extra","multi-rect",multi_rect,old["cases"]["default_ipl"]),
                *(("cases",name,check_case,row) for name,row in old["cases"].items())]
        for repeat in range(1,args.repeats+1):
            for name in REPEAT_CASES:
                extra = name == "multi-rect"
                work.append(("stress",f"{name}-repeat-{repeat}",multi_rect if extra else check_case,
                             old["cases"]["default_ipl" if extra else name]))
        with ThreadPoolExecutor(args.jobs) as pool:
            tasks = {}
            for index,(section,name,check,row) in enumerate(work):
                cpu = cpus[index % min(args.jobs,len(cpus))]
                folder = out/name
                folder.mkdir()
                record = dict(cpu=cpu)
                tasks[pool.submit(check,args,folder,row,cpu,record)] = section,name,record
            for task in as_completed(tasks):
                section,name,record = tasks[task]
                try:
                    task.result()
                    record["status"] = "PASS"
                except Exception as error:
                    record.update(status="FAIL",error=str(error),artifacts=str(out/name))
                record["processes"] = {path.name.removesuffix(".exit.json"):json.loads(path.read_bytes())
                                       for path in sorted((out/name).glob("*.exit.json"))}
                report[section][name] = record
                print(name,record["status"],record.get("error",""),flush=True)
                pin.save(manifest,report)
        bad = [name for section in ("cases","extra","rollback","stress") for name,row in report[section].items() if row["status"]!="PASS"]
        pin.require(not bad,f"Failed checks: {bad}")
        pin.require(release(args,old)[:2] == (report["candidate"],report["candidate_build"]),"Candidate changed")
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL",error=str(error))
        raise
    finally:
        pin.save(manifest,report)
        print(report["status"],manifest,flush=True)


if __name__ == "__main__":
    main()
