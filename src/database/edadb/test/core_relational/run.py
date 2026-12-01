"""Serial, pinned product Tcl runs; only 'timing' produces performance samples."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

import audit
from build import HERE, ROOT, fresh, sha

PERF = ROOT/"scripts/edadb/performance"
BASE = json.loads((PERF/"duckdb-filler/results/full-comparison/manifest.json").read_text())
WORK = ROOT/"scripts/design/sky130_gcd"
FILLER = WORK/"result/iPL_filler_result.def"
TCL = PERF/"benchmark.tcl"
ROUTES = ("native","sqlite","duckdb","candidate")
FIXTURE_CPUS = (16,17,18)


def save(path, data):
    path.write_text(json.dumps(data, indent=2)+"\n")


def binaries(candidate):
    paths = {key:Path(BASE["binaries"][key]["path"]) for key in ROUTES[:-1]}
    hashes = {key:sha(path) for key,path in paths.items()}
    if any(hashes[key] != BASE["binaries"][key]["sha256"] for key in paths):
        raise ValueError("Frozen milestone mismatch")
    if sha(FILLER)!=BASE["input_sha256"] or sha(TCL)!=BASE["benchmark_sha256"]:
        raise ValueError("Input or Tcl driver changed")
    paths["candidate"] = candidate.resolve()
    hashes["candidate"] = sha(paths["candidate"])
    if hashes["candidate"] != json.loads((candidate.parent/"build.json").read_text())["binary_sha256"]:
        raise ValueError("Candidate does not match the private build")
    return paths, hashes


def product(binary, mode, directory, label, source, db, duck=False, reject=False, *, count_probe=None, cpu=2,
            nested_root=None, rss_file=None, failure_marker=None):
    if mode=="write" and db.exists():
        raise FileExistsError(db)
    (db if mode=="read" else source).read_bytes()
    env = {key:value for key,value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_", "LD_PRELOAD"))}
    env.update(WORKSPACE=str(WORK), CONFIG_DIR=str(WORK/"iEDA_config"), FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"),
               DESIGN_TCL_SCRIPT_DIR=str(WORK/"script"), TCL_SCRIPT_DIR=str(WORK/"script"), DESIGN_TOP="gcd",
               NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null", INPUT_DEF=str(source),
               EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered", EDADB_STAGE_TIMING="0",
               PERF_MODE=mode, EDADB_DB_PATH=str(db), OUTPUT_DEF=str(directory/(label+".def")))
    if count_probe is not None:
        env["LD_PRELOAD"] = str(count_probe.resolve())
    if nested_root is not None:
        if mode != "write" or not duck:
            raise ValueError("Nested root selection is only for DuckDB creation")
        env["EDADB_DUCKDB_NESTED_ROOT"] = nested_root
    command = ["taskset","-c",str(cpu)]
    if rss_file is not None:
        command.extend(["/usr/bin/time","-f","%M","-o",rss_file])
    log = directory/(label+".log")
    with log.open("x") as stream:
        proc = subprocess.run([*command,binary,"-script",TCL], cwd=directory, env=env,
                              stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    content = log.read_text(errors="replace")
    metrics = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$",content,re.M)
    if duck and content.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
        raise ValueError(f"Unexpected DuckDB configuration: {log}")
    if reject or failure_marker is not None:
        marker = failure_marker or "duplicate key"
        if proc.returncode <= 0 or metrics or marker not in content.lower() or "while executing" not in content:
            raise ValueError(f"Expected Tcl failure ({marker}): {log}, exit={proc.returncode}, metrics={metrics}")
        return proc.returncode
    if proc.returncode or [phase for phase,_ in metrics] != (
            ["native_def_read","native_def_write"] if mode=="native" else ["edadb_"+mode]):
        raise ValueError(f"Incomplete product command: {log}, exit={proc.returncode}")
    return {phase:int(us)/1000 for phase,us in metrics}


def cycle(paths, directory, index, writer=None):
    exports = {}
    for offset in (0,1,3,2):
        route = ROUTES[(index+offset)%4]
        label = f"{index}-{route}"
        db = directory/(label+".db")
        for mode in (("native",) if route=="native" else ("write","read")):
            name = label+"-"+mode
            metrics = product(paths[route],mode,directory,name,FILLER,db,route in ("duckdb","candidate"))
            digest = ""
            if mode != "write":
                digest = exports[route] = sha(directory/(name+".def"))
            if writer:
                for phase,ms in metrics.items():
                    writer.writerow([index,route,phase,ms,digest])
    if set(exports.values()) != {BASE["canonical_sha256"]}:
        raise ValueError(f"Same-round native oracle mismatch: {exports}")
    return exports


def correctness(paths, directory):
    checks = {"exports":cycle(paths,directory,0)}
    old = directory/"0-duckdb.db"
    new = directory/"0-candidate.db"
    checks["tables"] = audit.compare(old,new)
    save(directory/"tables.json", checks["tables"])
    if not audit.validate(checks["tables"]):
        raise ValueError("Full table difference; inspect tables.json")
    seed = Path(BASE["raw_logs"])/"1-duckdb.db"
    historical = audit.compare(seed,new)
    save(directory/"historical-tables.json",historical)
    if not audit.validate(historical):
        raise ValueError("Historical DuckDB differs; inspect historical-tables.json")
    checks["historical"] = dict(path=str(seed),sha256=sha(seed),tables=historical)
    original = FILLER.read_text()
    first = re.search(r"^COMPONENTS 2604 ;\n(\s*- .*?;)",original,re.M|re.S)
    if not first or original.count("END COMPONENTS") != 1:
        raise ValueError("Review duplicate Instance fixture")
    bad = directory/"duplicate-input.def"
    bad.write_text(original.replace("COMPONENTS 2604 ;","COMPONENTS 2605 ;").replace(
        "END COMPONENTS",first[1]+"\nEND COMPONENTS"))
    checks["duplicate_sha256"] = sha(bad)
    for route in ("duckdb","candidate"):
        label = "duplicate-"+route
        db = directory/(label+".db")
        exit_code = product(paths[route],"write",directory,label,bad,db,duck=True,reject=True)
        rows = audit.compare(old, db, empty=True)
        checks[label] = {"exit":exit_code, "rows":rows}
        save(directory/(label+".json"),checks[label])
        if not audit.validate(rows, empty=True):
            raise ValueError(f"Partial design survived {label}")
    return checks


def fixture_suite(paths, directory, fixtures):
    cases = json.loads((HERE.parent/"acceptance/regression.json").read_text())["results"]
    results = {}
    def one(index_case):
        index,case = index_case
        cpu = FIXTURE_CPUS[index % len(FIXTURE_CPUS)]
        name = case["case"]
        folder = directory/name
        folder.mkdir()
        source, db = fixtures/(name+".def"), folder/"design.db"
        try:
            product(paths["sqlite"],"native",folder,"direct",source,db,cpu=cpu)
            product(paths["candidate"],"write",folder,"write",source,db,duck=True,cpu=cpu)
            product(paths["candidate"],"read",folder,"read",source,db,duck=True,cpu=cpu)
            expected,actual = folder/"direct.def",folder/"read.def"
            exact = sha(expected)==sha(actual)
            match = exact
            if not exact and case["comparison"]=="normalized_root_order":
                normalize = [sys.executable, HERE.parent/"normalize_def_for_diff.py"]
                match = subprocess.check_output([*normalize,expected])==subprocess.check_output([*normalize,actual])
            return name,dict(pass_def=match,strict=exact,input=sha(source),direct=sha(expected),restored=sha(actual),cpu=cpu)
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            return name,dict(pass_def=False,error=str(error),cpu=cpu)
    with ThreadPoolExecutor(len(FIXTURE_CPUS)) as pool:
        for name,row in pool.map(one,enumerate(cases)):
            results[name] = row
            save(directory/"cases.json",results)
    if len(results)!=15 or not all(item["pass_def"] for item in results.values()):
        raise ValueError("Fixture failures; inspect cases.json (not a complete pass)")
    return results


def timing(paths, directory, rounds):
    with (directory/"samples.tsv").open("x",buffering=1) as stream:
        writer = csv.writer(stream,delimiter="\t",lineterminator="\n")
        writer.writerow(["round","route","phase","ms","export_sha256"])
        for index in range(rounds+1):
            cycle(paths,directory,index,writer)
    with (directory/"samples.tsv").open() as stream:
        timing_rows = {(int(row["round"]),row["route"],row["phase"]):float(row["ms"])
                       for row in csv.DictReader(stream,delimiter="\t")}
    summary = {}
    for mode in ("write","read"):
        times = {route:[timing_rows[index,route,("native_def_" if route=="native" else "edadb_")+mode]
                        for index in range(1,rounds+1)] for route in ROUTES}
        summary[mode] = dict(median_ms={key:statistics.median(values) for key,values in times.items()},
                             candidate_over_baseline={key:[after/before for after,before in zip(times["candidate"],times[key])]
                                                       for key in ROUTES[:-1]})
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase",choices=("check","fixtures","timing"))
    parser.add_argument("candidate",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--fixtures",type=Path)
    parser.add_argument("--passed-check",type=Path)
    parser.add_argument("--rounds",type=int,default=3)
    args = parser.parse_args()
    paths,hashes = binaries(args.candidate)
    if args.phase=="timing":
        gate = json.loads(args.passed_check.read_text()) if args.passed_check else {}
        if gate.get("phase")!="check" or gate.get("status")!="PASS" or gate.get("hashes")!=hashes or args.rounds<3:
            parser.error("Need this candidate's passed check manifest and at least three formal rounds")
    if args.phase=="fixtures" and not args.fixtures:
        parser.error("--fixtures required")
    out = fresh(args.out)
    if args.phase=="check":
        result = correctness(paths,out)
    elif args.phase=="fixtures":
        result = fixture_suite(paths,out,args.fixtures.resolve())
    else:
        result = timing(paths,out,args.rounds)
    save(out/"manifest.json",dict(phase=args.phase,status="PASS",hashes=hashes,paths={k:str(v) for k,v in paths.items()},
                                 input=sha(FILLER),driver=sha(TCL),cpu=FIXTURE_CPUS if args.phase=="fixtures" else 2,
                                 duck_threads=1,result=result))


if __name__ == "__main__":
    main()
