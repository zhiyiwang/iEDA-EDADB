"""Run the untimed Pin acceptance gate in a new /tmp/pin-batch-check-v1.

python3 -B src/database/edadb/test/pin_batch/check.py --candidate-sha256 HANDOFF_SHA
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from check_product import (BASE, BASE_SHA, CACHE, DUCK, HERE, OUT, cache_case, fingerprint, identity,
                           lefs, locked, require, save, verify_case)
from fault_check import rollback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=8)
    parser.add_argument("--prepared-probe", action="store_true", help="use fault.so already built in otherwise empty output")
    args = parser.parse_args()
    require(re.fullmatch("[0-9a-f]{64}", args.candidate_sha256), "Supply final candidate SHA-256")
    ids, baseline = identity(args.candidate_sha256)
    compile_cmd = ["g++-10", "-std=c++17", "-O1", "-shared", "-fPIC", "-I"+str(DUCK), str(HERE/"fault.cpp"),
                   "-ldl", "-o", str(OUT/"fault.so")]
    if args.prepared_probe:
        require(set(OUT.iterdir()) == {OUT/"fault.so"}, "Refusing to overwrite previous output")
    else:
        OUT.mkdir()
        subprocess.run(compile_cmd, check=True)
    report = dict(phase="check", status="RUNNING", control_sha256=ids["control"]["sha256"],
                  candidate_sha256=ids["candidate"]["sha256"], identity=ids, jobs=args.jobs, cases={}, rollback={},
                  diff_columns=baseline["diff_columns"], mode="DuckDB threads=1, nested iNetSD, Instance128, Ordered")
    manifest = OUT/"manifest.json"
    save(manifest, report)
    try:
        prior = baseline["identity"]
        ids.update(cache_manifest=fingerprint(CACHE/"manifest.json", BASE_SHA), archived_manifest=fingerprint(BASE, BASE_SHA),
                   probe=fingerprint(OUT/"fault.so"), probe_build=compile_cmd, graph=locked(prior["graph"]), cli=locked(prior["cli"]))
        ids["drivers_lefs"] = [locked(row) for row in prior["code_and_lefs"]]
        ids["scripts"] = [fingerprint(HERE/file) for file in ("check.py","check_product.py","fault_check.py","fault.cpp","check.tcl")]
        args.cli, args.graph = Path(ids["cli"]["path"]), Path(ids["graph"]["path"])
        args.lefs = lefs()
        require(set(args.lefs) == {Path(row["path"]) for row in ids["drivers_lefs"]
                if Path(row["path"]).suffix in {".lef",".tlef"}}, "LEF inventory changed")
        cache = report["cache"] = {name: cache_case(name, baseline) for name in baseline["cases"]}
        cpus = sorted(os.sched_getaffinity(0))
        records = []
        def run(name, seed, cpu, fault, entry):
            if fault:
                rollback(args, name, cache[seed], cpu, entry)
            else:
                folder = OUT/name
                folder.mkdir()
                verify_case(args, name, folder, cache[name], cpu, entry)
            entry["status"] = "PASS"
        names = [("fault-first-child","pin_branches"), ("fault-second-batch","default_ipl"),
                 *((name, name) for name in cache)]
        with ThreadPoolExecutor(args.jobs) as pool:
            futures = {}
            for index, (name, seed) in enumerate(names):
                fault = name != seed
                cpu = cpus[index % min(args.jobs,len(cpus))]
                entry = dict(cpu=cpu)
                future = pool.submit(run, name, seed, cpu, fault, entry)
                futures[future] = (name, fault, entry)
            for future in as_completed(futures):
                name, fault, entry = futures[future]
                try:
                    future.result()
                except Exception as error:
                    entry.update(status="FAIL", error=str(error))
                report["rollback" if fault else "cases"][name] = entry
                records.append(entry["status"])
                print(name, entry["status"], entry.get("error", ""), flush=True)
                save(manifest, report)
        require(records == ["PASS"]*18, "See failing case or rollback records")
        require(all(identity(args.candidate_sha256)[0][key] == ids[key] for key in ("control","candidate","candidate_build")),
                "Build changed during check")
        require(cache == {name: cache_case(name, baseline) for name in cache}, "Reference cache changed")
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=str(error))
        raise
    finally:
        save(manifest, report)
        print(report["status"], manifest, flush=True)


if __name__ == "__main__":
    main()
