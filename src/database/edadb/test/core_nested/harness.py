"""Product acceptance and isolated, paired whole-command timings. Preflight invokes no iEDA."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from copy import copy
import json
import os
from pathlib import Path
import socket
import statistics
import subprocess
import sys

import storage

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"core_relational"))
from run import BASE, FILLER, ROOT, TCL, WORK, fresh, product, save, sha

FIXTURES = Path("/tmp/ieda-core-relational.c96GGbgb/fixtures")
CLI = Path("/tmp/ieda-compare.LaZAQ4aa/duck-sql")
CASES = HERE.parent/"core_relational/results/20261130-7e35b3c1/cases/cases.tsv"
SELECTOR = {"nested_root": "iNetSD"}
DESIGNS = ("filler", "routed_irt")
PAIRS = [("rel", "nested", "native", "sqlite"), ("native", "nested", "rel", "sqlite"),
         ("sqlite", "native", "rel", "nested")]


def order(index, design):
    if not index:
        return PAIRS[0]
    sequence = PAIRS[((index-1)//2) % len(PAIRS)]
    return sequence[::-1] if (index % 2 == 0) != (design == "routed_irt") else sequence


def clean_env():
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_", "LD_PRELOAD", "PATHS_"))}
    env.update(FOUNDRY_DIR=str(ROOT/"scripts/foundry/sky130"), SDC_FILE="/dev/null",
               DESIGN_TCL_SCRIPT_DIR=str(WORK/"script"), EDADB_BENCH_DUCKDB_THREADS="1",
               IEDA_EDADB_READ_MODE="ordered", EDADB_STAGE_TIMING="0")
    return env


def lefs():
    script = ('source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\n'
              'puts $TECH_LEF_PATH\nforeach path $LEF_PATH {puts $path}\n')
    paths = subprocess.check_output(["tclsh"], input=script, text=True, env=clean_env()).splitlines()
    if len(paths) < 3:
        raise ValueError("Expected Sky130 technology and cell LEFs")
    return list(map(Path, paths))


def inputs(args):
    with CASES.open() as stream:
        cases = {row["case"]: row for row in csv.DictReader(stream, delimiter="\t")}
    expected_cases = json.loads((HERE.parent/"acceptance/regression.json").read_text())["results"]
    if len(cases) != 15 or cases.keys() != {row["case"] for row in expected_cases}:
        raise ValueError("Incomplete fixture inventory")
    sources = {name: (args.fixtures/(name+".def")).resolve() for name in cases}
    for name, path in sources.items():
        if sha(path) != cases[name]["input"] or cases[name]["strict"] != "True":
            raise ValueError(f"Not the accepted fixture: {name}")
    sources["filler"] = FILLER
    oracles = {name: row["direct"] for name, row in cases.items()}
    oracles["filler"] = BASE["canonical_sha256"]
    controls = {name: Path(BASE["binaries"][name]["path"]) for name in ("sqlite","native")}
    for name, path in controls.items():
        if sha(path) != BASE["binaries"][name]["sha256"]:
            raise ValueError(f"Control changed: {path}")
    if (sha(FILLER) != BASE["input_sha256"] or sha(TCL) != BASE["benchmark_sha256"]
            or sha(args.cli) != BASE["duck_sql_sha256"]):
        raise ValueError("Filler, product Tcl or DuckDB SQL checker differs from manifest")
    if args.cpu not in os.sched_getaffinity(0):
        raise ValueError(f"CPU {args.cpu} is not available")
    return sources, oracles, dict(controls, rel=args.binary, nested=args.binary)


def fingerprints(args, sources, paths, lef_paths):
    scripts = [TCL, HERE/"harness.py", HERE/"storage.py", HERE.parent/"core_relational/run.py",
               HERE.parent/"ordered_paths/graph.cpp", WORK/"script/DB_script/db_path_setting.tcl",
               WORK/"script/DB_script/db_init_lef.tcl"]
    scripts.append(HERE/"fail_flush.cpp")
    files = dict(**paths, graph=args.graph, duck_sql=args.cli, fault_probe=args.fault_probe)
    missing = [str(path) for path in (args.binary,args.graph) if not path.is_file()]
    if args.phase != "preflight" and missing:
        raise ValueError("Missing released artifacts: " + ", ".join(missing))
    return dict(host=socket.gethostname(), cpu=args.cpu, duck_threads=1,
                binaries={key: dict(path=str(path), sha256=sha(path) if path.exists() else None)
                          for key,path in files.items()},
                inputs={key: sha(path) for key,path in sources.items()},
                code_and_lefs={str(path): sha(path) for path in scripts + lef_paths})


def command(route, mode, paths, folder, label, source, db, cpu, **opts):
    return product(paths[route], mode, folder, label, source, db, duck=route in ("rel","nested"),
                   cpu=cpu, **(SELECTOR if route == "nested" and mode == "write" else {}), **opts)


def strict(path, expected):
    actual = sha(path)
    if actual != expected:
        raise ValueError(f"Byte-strict DEF mismatch: {path}: {actual} != {expected}")
    return actual


def graph(args, folder, source, expected, lef_paths, virtual):
    records = {}
    for route in ("native","rel","nested"):
        log = folder/(route+"-graph.log")
        export = folder/(route+"-graph.def")
        db = "native" if route == "native" else folder/(route+".db")
        with log.open("x") as stream:
            subprocess.run(["taskset","-c",str(args.cpu),args.graph,db,source,export,*lef_paths],
                           env=clean_env(), cwd=folder, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=600)
        lines = log.read_bytes().splitlines()
        trace = [line for line in lines if line.startswith((b"BACKLINK\t", b"VIRTUAL\t"))]
        if (lines.count(b"GRAPH PASS") != 1 or not any(line.startswith(b"BACKLINK\t") for line in trace)
                or (virtual and not any(line.startswith(b"VIRTUAL\t") for line in trace))):
            raise ValueError(f"Incomplete live object-graph evidence: {log}")
        file = folder/(route+".graph")
        file.write_bytes(b"\n".join(trace)+b"\n")
        records[route] = dict(records=len(trace), graph=sha(file), export=strict(export, expected))
        if records[route] != records["native"]:
            raise ValueError(f"Object graph differs from native iDB: {log}")
    return records


def rollback(args, folder, source, paths, expected):
    marker = "injected failure after second iNetSD flush"
    for route in ("rel","nested"):
        label = "flush-failure-"+route
        db = folder/(label+".db")
        code = command(route,"write",paths,folder,label,source,db,args.cpu,count_probe=args.fault_probe,
                       failure_marker=marker.lower())
        errors = [line for line in (folder/(label+".log")).read_text(errors="replace").splitlines()
                  if marker in line]
        oracle = storage.Oracle(args.cli,args.cpu, failed=db, good=folder/(route+".db"))
        schema = oracle.schema("failed")
        counts = oracle.counts("failed", schema)
        save(folder/(label+".json"), dict(exit=code, errors=errors, sha256=sha(db), rows=counts))
        if schema != oracle.schema("good") or any(map(int, counts.values())):
            raise ValueError(f"Failed write left partial schema/data: {db}")
        retry = folder/("retry-"+route+".db")
        command(route,"write",paths,folder,"retry-"+route,source,retry,args.cpu)
        command(route,"read",paths,folder,"retry-read-"+route,source,retry,args.cpu)
        strict(folder/("retry-read-"+route+".def"), expected)
        retry_sql = storage.Oracle(args.cli,args.cpu, again=retry, good=folder/(route+".db"))
        if retry_sql.schema("again") != schema:
            raise ValueError(f"Retry layout changed: {retry}")
        diffs = retry_sql.differences({table: [storage.scan(alias,table,columns) for alias in ("good","again")]
                                       for table,columns in schema.items()})
        save(folder/("retry-"+route+".json"), diffs)
        if any(before != after or removed or added for before,after,removed,added in diffs.values()):
            raise ValueError(f"Retry contents changed: {retry}")


def acceptance(args, out, paths, sources, oracles, lef_paths):
    results = {}
    def one(item):
        index, name = item
        return check_case(args, index, name)

    def check_case(config, index, name):
        args = copy(config)
        args.cpu = sorted(os.sched_getaffinity(0))[index % len(os.sched_getaffinity(0))]
        folder = out/name
        folder.mkdir()
        source = sources[name]
        print(f"acceptance: {name}", flush=True)
        try:
            product(args.binary,"native",folder,"native",source,folder/"unused",cpu=args.cpu)
            expected = strict(folder/"native.def", oracles[name])
            exports = {}
            for route in ("rel","nested"):
                db = folder/(route+".db")
                command(route,"write",paths,folder,route+"-write",source,db,args.cpu)
                command(route,"read",paths,folder,route+"-read",source,db,args.cpu)
                exports[route] = strict(folder/(route+"-read.def"),expected)
            result = dict(strict=exports)
            if name in (*DESIGNS, "net_branches"):
                result["nets"] = storage.check(args.cli,args.cpu,folder)
                result["graph"] = graph(args,folder,source,expected,lef_paths,name=="net_branches")
            if name == "filler":
                rollback(args,folder,source,paths,expected)
                result["post_flush_rollback_and_fresh_path_retry"] = ["rel","nested"]
            return name, result
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return name, {"error": str(error)}
    with ThreadPoolExecutor(args.jobs) as pool:
        for name, result in pool.map(one, enumerate(dict.fromkeys((*DESIGNS, "net_branches", *sources)))):
            results[name] = result
            save(out/"cases.json", results)
    failed = [name for name,row in results.items() if "error" in row]
    if failed:
        raise ValueError(f"Acceptance failed: {failed}; see {out}/cases.json")
    return results


def timing(args, out, paths, sources, oracles):
    summary = {}
    with (out/"samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["design","round","route","phase","ms","process_peak_rss_kib","db_bytes","export_sha256"])
        for name in DESIGNS:
            records = {}
            for index in range(args.rounds+1):
                for route in order(index,name):
                    label = f"{name}-{index}-{route}"
                    db = out/(label+".db")
                    for mode in (("native",) if route=="native" else ("write","read")):
                        tag = label+"-"+mode
                        rss = out/(tag+".rss")
                        metrics = command(route,mode,paths,out,tag,sources[name],db,args.cpu,rss_file=rss)
                        digest = "" if mode=="write" else strict(out/(tag+".def"), oracles[name])
                        for metric,ms in metrics.items():
                            phase = metric.rsplit("_",1)[1]
                            peak = int(rss.read_text())
                            writer.writerow([name,index,route,phase,ms,peak,db.stat().st_size if db.exists() else "",digest])
                            if index:
                                records.setdefault((route,phase),[]).append((ms,peak))
                print(f"timing {name} round {index}/{args.rounds} PASS",flush=True)
            summary[name] = {}
            for phase in ("read","write"):
                values = {route:[row[0] for row in records[route,phase]] for route in paths}
                ratios = {route:[before/after for before,after in zip(series,values["nested"])]
                          for route,series in values.items() if route!="nested"}
                summary[name][phase] = dict(median_ms={r:statistics.median(s) for r,s in values.items()},
                    process_peak_rss_kib={r:statistics.median(row[1] for row in records[r,phase]) for r in paths},
                    paired_over_nested={r:dict(median=statistics.median(s), wins=sum(x>1 for x in s), ratios=s)
                                        for r,s in ratios.items()})
            save(out/"summary.json",summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase",choices=("preflight","check","timing"))
    parser.add_argument("binary",type=Path)
    parser.add_argument("out",type=Path)
    parser.add_argument("--fixtures",type=Path,default=FIXTURES)
    parser.add_argument("--cli",type=Path,default=CLI)
    parser.add_argument("--cpu",type=int,default=2)
    parser.add_argument("--rounds",type=int,default=6)
    parser.add_argument("--jobs",type=int,default=6)
    parser.add_argument("--passed-check",type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    args.graph = args.binary.parent/"graph"
    args.fault_probe = args.binary.parent/"fail_flush.so"
    sources, oracles, paths = inputs(args)
    lef_paths = lefs()
    identity = fingerprints(args,sources,paths,lef_paths)
    if args.phase == "preflight":
        print(json.dumps(identity,indent=2))
        return
    if args.rounds < 5 or args.jobs < 1:
        parser.error("require >=5 formal rounds and positive concurrency")
    if args.phase == "timing":
        gate = json.loads(args.passed_check.read_text()) if args.passed_check else {}
        if gate.get("status") != "PASS" or gate.get("phase") != "check" or gate.get("identity") != identity:
            parser.error("pass acceptance with the same binary, sources and driver first")
    out = fresh(args.out)
    results = acceptance(args,out,paths,sources,oracles,lef_paths) if args.phase=="check" else timing(args,out,paths,sources,oracles)
    save(out/"manifest.json",dict(identity=identity,phase=args.phase,status="PASS",result=results))


if __name__ == "__main__":
    main()
