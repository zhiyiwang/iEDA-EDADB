"""Observe the final product, never substituting DBConfig, a statement, or a result."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from read_scout import DUCK, GATE, HERE, fresh, pairs
from instance_window.check import Oracle, equal_sets, require, scan

BASE = Path("/tmp/pin-batch-duck-v1/iEDA")
FINAL = Path("/tmp/start-one-duck-final/iEDA")
SIZE = "262144"
ONE = "EDADB_DUCKDB_THREADS"
LEGACY = "EDADB_BENCH_DUCKDB_THREADS"


def parse(log, mode, knob):
    lines = log.read_text(errors="replace").splitlines()
    expected = ["EDADB_BENCH_CONFIG\tduckdb\tthreads\t1"] if knob == LEGACY else []
    require([line for line in lines if line.startswith("EDADB_BENCH_CONFIG")] == expected, f"Unexpected legacy SET: {log}")
    require(sum(bool(re.fullmatch(rf"EDADB_PERF\tedadb_{mode}\t\d+", line)) for line in lines) == 1, f"Incomplete command: {log}")
    counts = {}
    settings = {}
    for line in lines:
        if line.startswith("STARTUP_COUNT\t"):
            _, point, created, joined = line.split("\t")
            require(point not in counts, f"Duplicate marker: {point}")
            counts[point] = [int(created), int(joined)]
        if line.startswith("STARTUP_SETTING\t"):
            _, point, name, encoded = line.split("\t")
            snapshot = settings.setdefault(point, {})
            require(name not in snapshot and (encoded == "-" or encoded.startswith("+")), f"Bad setting: {line}")
            snapshot[name] = None if encoded == "-" else bytes.fromhex(encoded[1:]).decode()
    points = ["database_open", "connection_open"] + (["late_set"] if knob == LEGACY else []) + ["exit"]
    require(list(counts) == points and list(settings) == (["open", "late_set"] if knob == LEGACY else ["open"]),
            f"Missing observer boundary: {log}")
    for snapshot in settings.values():
        require(len(snapshot) == 159 and snapshot["threads"] == snapshot["worker_threads"]
                and snapshot["default_block_size"] == SIZE, f"Unexpected settings: {log}")
    if knob == ONE:
        require(settings["open"]["threads"] == "1" and all(value == [0, 0] for value in counts.values()),
                f"Early thread configuration not effective: {log}")
    else:
        workers, joins = counts["database_open"]
        require(workers > 0 and joins == 0 and counts["connection_open"] == [workers, 0]
                and int(settings["open"]["threads"]) > 1, f"No positive worker control: {log}")
        if knob == LEGACY:
            require(counts["late_set"] == [workers, workers] and settings["late_set"]["threads"] == "1",
                    f"Positive join control failed: {log}")
    return counts, settings


def observe(args, name, binary, mode, knob, db):
    log, export = args.out/(name+".log"), args.out/(name+".def")
    env = pairs.environment()
    del env[LEGACY]
    if knob:
        env[knob] = "1"
    env.update(LD_PRELOAD=str(args.probe), EDADB_DB_PATH=str(db), INPUT_DEF=str(args.input),
               PERF_MODE=mode, OUTPUT_DEF=str(export))
    command = ["taskset", "-c", str(args.cpu), str(binary), "-script", str(pairs.TCL)]
    with log.open("x") as stream:
        subprocess.run(command, env=env, cwd=args.out, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=120)
    counts, settings = parse(log, mode, knob)
    result = dict(command=command, startup_environment={knob: "1"} if knob else {}, mode=mode,
                  database=str(db), created_joined=counts, log=pairs.fingerprint(log))
    if mode == "read":
        result["ordered_def"] = pairs.fingerprint(export, args.native)
    return result, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cpu", type=int, default=17)
    args = parser.parse_args()
    gate = json.loads(GATE.read_text())
    require(gate["status"] == "PASS", "Missing accepted baseline")
    build_file = FINAL.parent/"build.json"
    build = json.loads(build_file.read_text())
    baseline = pairs.fingerprint(BASE, gate["candidate_sha256"])
    candidate = pairs.fingerprint(FINAL, build["binary_sha256"])
    manager = "include/edadb/backend/duckdb/DbManager4Duckdb.h"
    header = Path(build["core_path"])/manager
    require(build["engine"] == "duckdb" and build["reference_sha256"] == baseline["sha256"]
            and "EDADB_DUCKDB_THREADS" in header.read_text() and "EDADB_DUCKDB_BLOCK_SIZE" not in header.read_text()
            and pairs.sha(header) == build["snapshot"][manager], "Not the final threads-only snapshot")
    args.out = fresh(args.out)
    args.probe = args.out/"observer.so"
    args.input = pairs.WORK/"result"/pairs.DESIGNS["filler"]
    case = gate["cases"]["filler"]
    args.native = case["ordered_def"]["sha256"]
    sample = Path(case["database"]["path"])
    same_path = args.out/"write.db"
    source = HERE/"read_scout_product.cpp"
    compile_command = ["g++-10", "-O2", "-std=c++17", "-shared", "-fPIC", str(source), "-I"+str(DUCK),
                       "-L"+str(DUCK), "-Wl,-rpath,"+str(DUCK), "-lduckdb", "-ldl", "-o", str(args.probe)]
    subprocess.run(compile_command, check=True)
    report = dict(status="RUNNING", baseline=baseline, final=candidate, build=pairs.fingerprint(build_file),
                  header=pairs.fingerprint(header), fixture=pairs.fingerprint(sample, case["database"]["sha256"]),
                  input=pairs.fingerprint(args.input), driver=pairs.fingerprint(pairs.TCL), cpu=args.cpu,
                  observer=pairs.fingerprint(args.probe), observer_source=pairs.fingerprint(source),
                  checker=pairs.fingerprint(Path(__file__).resolve()), compile=compile_command, cases={}, snapshots={})
    snapshots = {}
    try:
        for name, binary, mode, knob, database in (
                ("baseline-read", BASE, "read", LEGACY, sample), ("final-read", FINAL, "read", ONE, sample),
                ("final-unset", FINAL, "read", None, sample), ("baseline-write", BASE, "write", LEGACY, same_path),
                ("final-write", FINAL, "write", ONE, same_path), ("final-reopen", FINAL, "read", ONE, same_path)):
            require(database.is_file() == (mode == "read"), f"Unexpected database state: {database}")
            row, records = observe(args, name, binary, mode, knob, database)
            report["cases"][name] = row
            snapshots[name] = records
            if name == "baseline-write":
                require(not Path(str(database)+".wal").exists(), "Uncheckpointed baseline: do not rename")
                database.rename(args.out/"baseline.db")
            row["snapshots"] = {}
            for point, snapshot in records.items():
                if "reference_settings" not in report:
                    report["reference_settings"] = snapshot
                reference = report["reference_settings"]
                require(snapshot.keys() == reference.keys(), "Incomplete settings")
                digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
                row["snapshots"][point] = digest
                report["snapshots"][digest] = {key: value for key, value in snapshot.items() if value != reference[key]}
        comparisons = report["settings_equal"] = {}
        for left, point, right in (("baseline-read", "late_set", "final-read"), ("baseline-read", "open", "final-unset"),
                                   ("baseline-write", "late_set", "final-write"), ("final-write", "open", "final-reopen")):
            require(snapshots[left][point] == snapshots[right]["open"], f"Settings differ: {left}/{right}")
            comparisons[f"{left}.{point} == {right}.open"] = len(snapshots[right]["open"])
        cli = Path(gate["identity"]["cli"]["path"])
        oracle = Oracle(cli, args.cpu, ref=args.out/"baseline.db", actual=same_path)
        schema = oracle.schema("ref")
        require(len(schema) == 41 and oracle.schema("actual") == schema, "Default relational schema changed")
        block = oracle.query("SELECT block_size FROM pragma_database_size() WHERE database_name IN ('ref','actual') ORDER BY database_name")
        require(block == [SIZE, SIZE], f"Unexpected actual block sizes: {block}")
        report["physical_block_bytes"] = list(map(int, block))
        equal_sets(oracle, {table: [scan(alias, table, columns) for alias in ("ref","actual")]
                            for table, columns in schema.items()}, report, "tables")
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=str(error))
        raise
    finally:
        pairs.save(args.out/"manifest.json", report)
        print(report["status"], args.out/"manifest.json", flush=True)


if __name__ == "__main__":
    main()
