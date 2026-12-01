"""Net-window DuckDB product acceptance, not timing.

Run check.py FINAL_CANDIDATE --candidate-sha256 FINAL_SHA256 [--jobs 8].

--control-only uses a separate output and cannot publish the formal PASS gate.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from instance_window.check import DUCK, INSTANCE, NET, Oracle, audit_pair, fingerprint, fresh, product, require
from core_nested.harness import ROOT, clean_env, lefs
from core_relational.build import sha

CONTROL = Path("/tmp/instance-window-duck-v1/iEDA")
GATE = Path("/tmp/net-window-check-v1")
ACCEPTED = HERE.parent/"instance_window/results/duckdb-check.json"
FAULT = "NW_CHECK_FAIL_SECOND_NET"
MARKER = "injected after second nonempty iNetSD flush"
NET_LIMIT = 64
INSTANCE_LIMIT = 128


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.replace(path)


def final_candidate(args):
    binary = fingerprint(args.candidate, args.candidate_sha256)
    path = args.candidate.parent/"build.json"
    metadata = json.loads(path.read_text())
    require(metadata["engine"] == "duckdb" and metadata["binary_sha256"] == binary["sha256"]
            and metadata["reference_sha256"] == sha(args.control), "Expected final DuckDB B built against A")
    core = ROOT/"src/database/edadb/core"
    current = {str(file.relative_to(core)): sha(file) for tree in ("include", "src")
               for file in (core/tree).rglob("*") if file.is_file()}
    require(current == metadata["snapshot"], f"Stale candidate core snapshot: {path}")
    require(metadata["writer_sha256"] == sha(ROOT/"src/database/manager/builder/def_builder/def_write_edadb.cpp")
            and metadata["schema_sha256"] == sha(ROOT/"src/database/edadb/idb/edadb_idb_schema.h"),
            f"Stale candidate writer or mapping: {path}")
    return dict(candidate=binary, candidate_build=fingerprint(path))


def preflight(args, out, identity):
    identity["baseline_manifest"] = fingerprint(ACCEPTED, "7a419f1bdea7b9a38d07d3a1ccaf7a445339fc0d549cfaa6f190fa6d411ab368")
    baseline = json.loads(ACCEPTED.read_text())
    prior = baseline["identity"]
    require(baseline["status"] == "PASS" and len(baseline["cases"]) == 16
            and prior["inputs"].keys() == baseline["cases"].keys(), "Incomplete control acceptance")
    identity["control"] = fingerprint(args.control, prior["candidate"]["sha256"])
    if not args.control_only:
        require(identity["control"]["sha256"] != identity["candidate"]["sha256"], "B is A")
    graph_manifest = Path(prior["previous"]["path"])
    identity["graph_manifest"] = fingerprint(graph_manifest, prior["previous"]["sha256"])
    graph_identity = json.loads(graph_manifest.read_text())["identity"]
    args.graph = Path(graph_identity["binaries"]["graph"]["path"])
    identity["graph"] = fingerprint(args.graph, graph_identity["binaries"]["graph"]["sha256"])
    args.cli = Path(prior["cli"]["path"])
    identity["cli"] = fingerprint(args.cli, prior["cli"]["sha256"])
    args.lefs = lefs()
    drivers = {Path(row["path"]): row["sha256"] for row in prior["code"]}
    require(set(args.lefs) == {path for path in drivers if path.suffix in (".lef", ".tlef")}, "LEF inventory changed")
    identity["code_and_lefs"] = [fingerprint(path, digest) for path, digest in drivers.items()]
    identity["code_and_lefs"].extend(fingerprint(path) for path in
                                     (HERE/"check.py", HERE/"probe.cpp", HERE.parent/"core_nested/harness.py"))
    args.probe = out/"probe.so"
    command = ["g++-10", "-std=c++17", "-O1", "-shared", "-fPIC", "-I"+str(DUCK), str(HERE/"probe.cpp"),
               "-ldl", "-o", str(args.probe)]
    subprocess.run(command, check=True)
    identity.update(probe=fingerprint(args.probe), probe_build=command, jobs=args.jobs, duck_threads=1,
                    read_mode="ordered", nested_root=NET, net_root_limit=NET_LIMIT, instance_window=INSTANCE_LIMIT,
                    flush_measurement="Successful nonempty Appender flushes and rows; encoded bytes are not measured.")
    identity["inputs"] = {name: fingerprint(Path(row["path"]), row["sha256"]) for name, row in prior["inputs"].items()}
    return {name: (Path(row["path"]), baseline["cases"][name]["native"]["sha256"])
            for name, row in identity["inputs"].items()}


def run_graph(args, folder, route, source, expected, cpu):
    database = "native" if route == "native" else folder/(route+".db")
    export = folder/(route+"-graph.def")
    log = folder/(route+"-graph.log")
    with log.open("x") as stream:
        subprocess.run(["taskset", "-c", str(cpu), args.graph, database, source, export, *args.lefs],
                       cwd=folder, env=clean_env(), stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=600)
    lines = log.read_bytes().splitlines()
    trace = [line for line in lines if line.startswith((b"BACKLINK\t", b"VIRTUAL\t"))]
    backlinks = sum(line.startswith(b"BACKLINK\t") for line in trace)
    virtual = len(trace) - backlinks
    require(lines.count(b"GRAPH PASS") == 1 and backlinks and (folder.name != "net_branches" or virtual),
            f"Incomplete live iDB graph: {log}")
    return dict(trace_sha256=hashlib.sha256(b"\n".join(trace)+b"\n").hexdigest(), backlinks=backlinks, virtual=virtual,
                export_sha256=fingerprint(export, expected)["sha256"])


def flushes(log):
    batches = defaultdict(list)
    for line in log.read_text(errors="replace").splitlines():
        if line.startswith("NW_FLUSH"):
            match = re.fullmatch(r"NW_FLUSH\t([^\t]+)\t([1-9]\d*)", line)
            require(match, f"Invalid probe record: {line}")
            batches[match[1]].append(int(match[2]))
    return batches


def def_count(path, section):
    count, = re.findall(rf"^{section}\s+(\d+)\s*;\s*$", path.read_text(), re.M)
    return int(count)


def verify_counts(log, route, rows, native, record):
    batches = flushes(log)
    totals = {table: sum(sizes) for table, sizes in batches.items()}
    require(totals == {table: count for table, count in rows.items() if count}, f"Probe/SQL row mismatch: {log}")
    sizes = batches[NET]
    count = def_count(native, "NETS")
    record["net_flush"] = dict(nonempty_flushes=len(sizes), total_rows=sum(sizes), sql_rows=rows[NET],
                               native_def_nets=count, sizes=sizes)
    require(count == rows[NET] and count > NET_LIMIT, f"Unexpected native Net inventory: {log}")
    if route == "control":
        require(sizes == [1]*count, f"A did not flush individual Nets: {log}")
    else:
        require(2 <= len(sizes) < count and max(sizes) <= NET_LIMIT, f"B did not batch bounded Nets: {log}")
    instances = def_count(native, "COMPONENTS")
    full, tail = divmod(instances, INSTANCE_LIMIT)
    require(batches[INSTANCE] == [INSTANCE_LIMIT]*full + ([tail] if tail else []), f"Not Instance128: {log}")
    record.update(instance_flush_sizes=batches[INSTANCE], flushed_rows=totals)


def check_case(args, folder, source, expected, cpu, record):
    folder.mkdir()
    native = folder/"native.def"
    product(args.control, "native", folder, "native", source, folder/"unused", cpu=cpu)
    record.update(cpu=cpu, native=fingerprint(native, expected), graph={})
    record["graph"]["native"] = run_graph(args, folder, "native", source, expected, cpu)
    routes = ["control"] if args.control_only else ["control", "candidate"]
    for route in routes:
        db = folder/(route+".db")
        binary = getattr(args, route)
        product(binary, "write", folder, route+"-write", source, db, cpu=cpu, duck=True, nested_root=NET,
                count_probe=args.probe)
        product(binary, "read", folder, route+"-read", source, db, cpu=cpu, duck=True)
        record[route] = dict(database=fingerprint(db), ordered_def=fingerprint(folder/(route+"-read.def"), expected))
        record["graph"][route] = run_graph(args, folder, route, source, expected, cpu)
        require(record["graph"][route] == record["graph"]["native"], f"{route} iDB graph differs from native")
    if args.control_only:
        oracle = Oracle(args.cli, cpu, actual=folder/"control.db")
        schema = oracle.schema("actual")
        require(len(schema) == 34, "Expected 34 tables")
        counts = {table: int(count) for table, count in oracle.counts("actual", schema).items()}
        verify_counts(folder/"control-write.log", "control", counts, native, record["control"])
    else:
        audit_pair(args, cpu, folder/"control.db", folder/"candidate.db", record)
        for index, route in enumerate(routes):
            counts = {table: result[index] for table, result in record["tables"].items()}
            verify_counts(folder/(route+"-write.log"), route, counts, native, record[route])
    record["status"] = "PASS"


def rollback(args, folder, route, binary, source, expected, cpu, case, record):
    folder.mkdir()
    failed = folder/"failed.db"
    good = folder.parent/"filler"/(route+".db")
    os.environ[FAULT] = "1"
    try:
        record["tcl_exit"] = product(binary, "write", folder, "fault", source, failed, cpu=cpu, duck=True,
                                     nested_root=NET, count_probe=args.probe, failure_marker=MARKER.lower())
    finally:
        os.environ.pop(FAULT)
    log = folder/"fault.log"
    batches = flushes(log)
    record["completed_net_batches"] = batches[NET]
    require(len(batches[NET]) == 2 and batches[NET] == case["net_flush"]["sizes"][:2]
            and batches[INSTANCE] == case["instance_flush_sizes"], "Unexpected injection point")
    require(re.search(r'while executing\s+"edadb_write -edadb_db_path ', log.read_text(errors="replace")),
            "Expected failure from Tcl edadb_write")
    audit_pair(args, cpu, good, failed, record, empty=True)
    record["failed_database"] = fingerprint(failed)
    retry = folder/"retry.db"
    product(binary, "write", folder, "retry-write", source, retry, cpu=cpu, duck=True, nested_root=NET)
    product(binary, "read", folder, "retry-read", source, retry, cpu=cpu, duck=True)
    recovery = record["fresh_path_retry"] = dict(database=fingerprint(retry),
                                                 ordered_def=fingerprint(folder/"retry-read.def", expected))
    audit_pair(args, cpu, good, retry, recovery)
    record["status"] = "PASS"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, nargs="?")
    parser.add_argument("out", type=Path, nargs="?")
    parser.add_argument("--control", type=Path, default=CONTROL)
    parser.add_argument("--candidate-sha256", help="final binary digest from the build handoff")
    parser.add_argument("--control-only", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=8)
    args = parser.parse_args()
    args.control = args.control.resolve()
    if not args.control_only and not (args.candidate and re.fullmatch(r"[0-9a-f]{64}", args.candidate_sha256 or "")):
        parser.error("full acceptance requires the final candidate path and --candidate-sha256")
    if args.candidate:
        args.candidate = args.candidate.resolve()
    out = (args.out or (Path("/tmp/net-window-control-v1") if args.control_only else GATE)).resolve()
    if args.control_only and out == GATE:
        parser.error("control-only evidence cannot occupy the formal gate")
    identity = {} if args.control_only else final_candidate(args)
    os.environ.pop(FAULT, None)
    out = fresh(out)
    manifest = out/"manifest.json"
    report = dict(phase="control-only" if args.control_only else "check", status="RUNNING", identity=identity, cases={},
                  diff_columns=["control_rows", "candidate_rows", "control_except_all_candidate", "candidate_except_all_control"])
    save(manifest, report)
    try:
        cases = preflight(args, out, report["identity"])
        cpus = sorted(os.sched_getaffinity(0))
        with ThreadPoolExecutor(args.jobs) as pool:
            records = {name: {} for name in cases}
            futures = {pool.submit(check_case, args, out/name, source, expected, cpus[index % len(cpus)],
                                   records[name]): name for index, (name, (source, expected)) in enumerate(cases.items())}
            for future in as_completed(futures):
                name = futures[future]
                try:
                    future.result()
                except Exception as error:
                    records[name].update(status="FAIL", error=str(error))
                report["cases"][name] = records[name]
                print(f"{name}: {records[name]['status']} {records[name].get('error', '')}", flush=True)
                save(manifest, report)
        failures = [name for name, row in records.items() if row["status"] != "PASS"]
        require(not failures, f"Case failures: {failures}")
        report["rollback"] = {}
        for route in (("control",) if args.control_only else ("control", "candidate")):
            entry = report["rollback"][route] = {}
            rollback(args, out/("rollback-"+route), route, getattr(args, route), *cases["filler"], cpus[0],
                     records["filler"][route], entry)
            fingerprint(getattr(args, route), report["identity"][route]["sha256"])
        if not args.control_only:
            require(all(identity[key] == row for key, row in final_candidate(args).items()), "Final build changed")
        report["status"] = "CONTROL_ONLY" if args.control_only else "PASS"
    except Exception as error:
        report.update(status="FAIL", error=str(error))
        raise
    finally:
        save(manifest, report)
        print(f"{report['status']}: {manifest}", flush=True)


if __name__ == "__main__":
    main()
