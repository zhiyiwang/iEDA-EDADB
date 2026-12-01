"""DuckDB Instance-window product acceptance; never use these probed runs for timing.

python3 check.py CANDIDATE /tmp/new-check --jobs 8 [--probe /tmp/probe.so]
Use --fresh-control to regenerate native DEFs and reference DBs instead of reusing v4.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REL = HERE.parent / "core_relational"
NEST = HERE.parent / "core_nested"
sys.dont_write_bytecode = True
sys.path[:0] = [str(REL), str(NEST)]
from run import BASE, FILLER, TCL, audit, fresh, product, save, sha
from storage import NET, PAYLOAD, Oracle, scan

PREVIOUS = NEST / "results/check/manifest.json"
CASES = REL / "results/20261130-7e35b3c1/cases/cases.tsv"
FIXTURES = Path("/tmp/ieda-core-relational.c96GGbgb/fixtures")
REFERENCE = Path("/tmp/nested-check-v4")
DUCK = Path("/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6")
DB_HASHES = {
    "filler": "9f97af14942cf8c4a78734a64530abf33160947b960d0c56957d7ec7ec0bd3e6",
    "routed_irt": "5ec5202b32e93e1a9f0178551ce8356fee48127c57233bee720d01d8fc590339",
    "instance_branches": "f69d08e068afe10c462f7cd33eb1d6dfb54739df85d1c92c509938ca8dfaf316",
}
WINDOW = 128
INSTANCE = "iInstSD"
MARKER = "injected after second iInstSD flush"
FAULT_ENV = "IW_CHECK_FAIL_SECOND"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fingerprint(path, expected=None):
    actual = sha(path)
    require(expected is None or actual == expected, f"{path}: {actual} != {expected}")
    return {"path": str(path.resolve()), "sha256": actual}


def preflight(args, out, identity):
    previous = fingerprint(PREVIOUS, "75d25fcfefdda6dbbef6fc177980a1b1c9cf7ab9af6320f2197b5bfb7608bc76")
    accepted = json.loads(PREVIOUS.read_text())
    prior = accepted["identity"]
    identity.update(previous=previous, jobs=args.jobs, window=WINDOW, duck_threads=1,
                    read_mode="ordered", write_nested_root=NET, fresh_control=args.fresh_control)
    identity["code"] = [fingerprint(Path(name), digest) for name, digest in prior["code_and_lefs"].items()
                        if Path(name).suffix in (".lef", ".tlef", ".tcl") or Path(name) in (REL/"run.py", NEST/"storage.py")]
    identity["control"] = fingerprint(args.control, prior["binaries"]["nested"]["sha256"])
    identity["cli"] = fingerprint(args.cli, prior["binaries"]["duck_sql"]["sha256"])
    build_path = args.candidate.parent/"build.json"
    build = json.loads(build_path.read_text())
    identity["candidate_build"] = fingerprint(build_path)
    identity["candidate"] = fingerprint(args.candidate, build["binary_sha256"])
    require(build["engine"] == "duckdb" and build["reference_sha256"] == identity["control"]["sha256"]
            and build["binary_sha256"] != build["reference_sha256"], "Need a distinct candidate built against control")
    identity["code"].extend(fingerprint(path) for path in (HERE/"check.py", HERE/"probe.cpp", REL/"audit.py", REL/"build.py"))
    if not args.probe:
        args.probe = out/"probe.so"
        command = ["g++-10", "-std=c++17", "-O1", "-fPIC", "-shared", "-I"+str(DUCK), str(HERE/"probe.cpp"),
                   "-ldl", "-o", str(args.probe)]
        subprocess.run(command, check=True)
        identity["probe_build"] = command
    identity["probe"] = fingerprint(args.probe)
    identity["fixtures_manifest"] = fingerprint(CASES, "abb724a4eb562092b04ff7ad4e88db428d470b0ccbbbf9d1372dc84aa5ed2a7b")
    with CASES.open() as stream:
        native = {row["case"]: row["direct"] for row in csv.DictReader(stream, delimiter="\t")
                  if row["pass_def"] == row["strict"] == "True"}
    native["filler"] = BASE["canonical_sha256"]
    require(len(native) == 16 and native.keys() == prior["inputs"].keys(), "Incomplete fixture inventory")
    if not args.fresh_control:
        fingerprint(args.reference/"manifest.json", previous["sha256"])
    sources = {name: FILLER if name == "filler" else args.fixtures/(name+".def") for name in native}
    identity["inputs"] = {name: fingerprint(path, prior["inputs"][name]) for name, path in sources.items()}
    for name, expected in native.items():
        require(accepted["result"][name]["strict"]["nested"] == expected, f"Conflicting DEF oracles: {name}")
    if not args.fresh_control:
        identity["cached_native"] = {name: fingerprint(args.reference/name/"native.def", expected)
                                     for name, expected in native.items()}
        identity["cached_databases"] = {name: fingerprint(args.reference/name/"nested.db", expected)
                                        for name, expected in DB_HASHES.items()}
        for name in DB_HASHES:
            require(not (args.reference/name/"nested.db.wal").exists(), f"Unverified cached WAL: {name}")
    return sources, native


def equal_sets(oracle, projections, record, key):
    rows = record[key] = oracle.differences(projections)
    require(rows.keys() == projections.keys(), f"Incomplete {key} audit")
    for table, (before, after, removed, added) in rows.items():
        require(before == after and removed == added == 0, f"{key}: {table}: {rows[table]}")


def audit_pair(args, cpu, control, candidate, record, *, empty=False):
    oracle = Oracle(args.cli, cpu, ref=control, actual=candidate)
    catalogs = {**audit.CATALOGS, "duckdb_tables()": "schema_name,table_name,sql"}
    aliases = ("ref", "actual")
    equal_sets(oracle, {catalog: [f"SELECT {fields} FROM {catalog} WHERE database_name='{alias}'"
                                  for alias in aliases] for catalog, fields in catalogs.items()}, record, "catalogs")
    schema = oracle.schema("ref")
    require(len(schema) == 34 and schema[NET][PAYLOAD].startswith("STRUCT(") and
            not any(name.startswith(NET+"__") for name in schema), "Not the accepted Net-only nested layout")
    if empty:
        rows = record["reopened_rows"] = {table: int(count) for table, count in oracle.counts("actual", schema).items()}
        require(rows.keys() == schema.keys() and not any(rows.values()), f"Failed write persisted rows: {rows}")
    else:
        equal_sets(oracle, {table: [scan(alias, table, columns) for alias in aliases]
                            for table, columns in schema.items()}, record, "tables")


def flushes(log):
    batches = defaultdict(list)
    for line in log.read_text(errors="replace").splitlines():
        if line.startswith("IW_FLUSH\t"):
            _, table, count = line.split("\t")
            require(int(count) > 0, f"Invalid flush: {line}")
            batches[table].append(int(count))
    return batches


def verify_flushes(log, source, rows, record):
    batches = flushes(log)
    sizes = batches[INSTANCE]
    components, = re.findall(r"^COMPONENTS (\d+) ;$", source.read_text(), re.M)
    count = int(components)
    full, tail = divmod(count, WINDOW)
    record["instance_flush"] = dict(sizes=sizes, total=sum(sizes), def_components=count, sql_rows=rows[INSTANCE])
    require(count == rows[INSTANCE] and sizes == [WINDOW]*full + ([tail] if tail else []),
            f"{log}: flush sizes {sizes} vs {count} DEF / {rows[INSTANCE]} stored instances")
    record["flushed_rows"] = {table: sum(counts) for table, counts in batches.items()}
    require(record["flushed_rows"] == {table: count for table, count in rows.items() if count},
            f"{log}: flushed and independently stored rows differ")


def check_case(args, out, name, source, expected, cpu, record):
    folder = out/name
    folder.mkdir()
    record.update(cpu=cpu, status="RUNNING")
    db = folder/"candidate.db"
    def run(binary, mode, label, database, **options):
        return product(binary, mode, folder, label, source, database, duck=mode != "native", cpu=cpu,
                       nested_root=NET if mode == "write" else None, **options)

    native = args.reference/name/"native.def"
    if args.fresh_control:
        run(args.control, "native", "native", folder/"unused")
        native = folder/"native.def"
    record["native"] = fingerprint(native, expected)
    run(args.candidate, "write", "write", db, count_probe=args.probe)
    run(args.candidate, "read", "read", db)
    record["ordered_def"] = fingerprint(folder/"read.def", expected)
    record["database"] = fingerprint(db)
    oracle = Oracle(args.cli, cpu, actual=db)
    if name in DB_HASHES:
        reference = args.reference/name/"nested.db"
        if args.fresh_control:
            reference = folder/"control.db"
            run(args.control, "write", "control-write", reference)
        record["control_db"] = fingerprint(reference)
        audit_pair(args, cpu, reference, db, record)
        rows = {table: counts[1] for table, counts in record["tables"].items()}
        run(args.control, "read", "control-read-candidate", db)
        record["control_read_candidate"] = fingerprint(folder/"control-read-candidate.def", expected)
    else:
        rows = {table: int(count) for table, count in oracle.counts("actual", oracle.schema("actual")).items()}
    verify_flushes(folder/"write.log", source, rows, record)
    if name == "instance_branches":
        halo = oracle.query("SELECT to_json(struct_pack(name:=_name_sd, l:=_halo_sd__extend_left,"
                            "b:=_halo_sd__extend_bottom, r:=_halo_sd__extend_right, t:=_halo_sd__extend_top,"
                            "soft:=_halo_sd__is_soft, dist:=_route_halo_sd__route_distance_sd,"
                            "bottom:=_route_halo_sd__layer_bottom_name_sd, top:=_route_halo_sd__layer_top_name_sd))"
                            " FROM actual.iInstSD WHERE _halo_sd__extend_left IS NOT NULL"
                            " OR _route_halo_sd__route_distance_sd IS NOT NULL")
        record["nonempty_halo"] = [json.loads(line) for line in halo]
        require(record["nonempty_halo"] == [dict(name="ctrl/_34_", l=10, b=20, r=30, t=40, soft=True,
                                                 dist=100, bottom="met1", top="met3")], "Nonempty Halo mismatch")
    record["status"] = "PASS"


def rollback(args, out, source, expected, cpu, record):
    folder = out/"rollback"
    folder.mkdir()
    good = out/"filler/candidate.db"
    failed = folder/"failed.db"
    os.environ[FAULT_ENV] = "1"
    try:
        record["tcl_exit"] = product(args.candidate, "write", folder, "fault", source, failed, duck=True, cpu=cpu,
                                     nested_root=NET, count_probe=args.probe, failure_marker=MARKER.lower())
    finally:
        os.environ.pop(FAULT_ENV)
    log = folder/"fault.log"
    record["successful_instance_flushes_before_abort"] = flushes(log)[INSTANCE]
    require(record["successful_instance_flushes_before_abort"] == [WINDOW, WINDOW] and
            re.search(r'while executing\s+"edadb_write -edadb_db_path ', log.read_text(errors="replace")),
            f"Not the expected second window / Tcl command: {log}")
    audit_pair(args, cpu, good, failed, record, empty=True)
    record["failed_database"] = fingerprint(failed)
    retry = folder/"retry.db"
    product(args.candidate, "write", folder, "retry-write", source, retry, duck=True, cpu=cpu, nested_root=NET)
    product(args.candidate, "read", folder, "retry-read", source, retry, duck=True, cpu=cpu)
    record["fresh_path_retry"] = dict(database=fingerprint(retry), ordered_def=fingerprint(folder/"retry-read.def", expected))
    audit_pair(args, cpu, good, retry, record["fresh_path_retry"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("out", type=Path, help="new directory under /tmp")
    parser.add_argument("--control", type=Path, default=Path("/tmp/ieda-core-nested-v2/iEDA"))
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--cli", type=Path, default=Path("/tmp/ieda-compare.LaZAQ4aa/duck-sql"))
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--fresh-control", action="store_true")
    parser.add_argument("--probe", type=Path, help="prebuilt probe; default builds probe.cpp in output")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=1)
    args = parser.parse_args()
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.resolve())
    os.environ.pop(FAULT_ENV, None)
    cpus = sorted(os.sched_getaffinity(0))
    out = fresh(args.out)
    report = dict(phase="check", status="RUNNING", identity={}, cases={},
                  diff_columns=["control_rows", "candidate_rows", "control_except_all_candidate", "candidate_except_all_control"])
    manifest = out/"manifest.json"
    try:
        sources, native = preflight(args, out, report["identity"])
        save(manifest, report)
        names = list(dict.fromkeys([*DB_HASHES, *sources]))
        with ThreadPoolExecutor(args.jobs) as pool:
            records = {name: {} for name in names}
            futures = {pool.submit(check_case, args, out, name, sources[name], native[name],
                                   cpus[index % len(cpus)], records[name]): name for index, name in enumerate(names)}
            for future in as_completed(futures):
                name = futures[future]
                try:
                    future.result()
                except Exception as error:
                    records[name].update(status="FAIL", error=str(error))
                report["cases"][name] = records[name]
                print(f"{name}: {records[name]['status']} {records[name].get('error', '')}", flush=True)
                save(manifest, report)
        failures = [name for name, result in records.items() if result["status"] != "PASS"]
        require(not failures, f"Fixture failures: {failures}")
        report["rollback"] = {}
        rollback(args, out, sources["filler"], native["filler"], cpus[0], report["rollback"])
        report["status"] = "PASS"
    except Exception as error:
        report.update(status="FAIL", error=str(error))
        raise
    finally:
        save(manifest, report)
        print(f"{report['status']}: {manifest}", flush=True)


if __name__ == "__main__":
    main()
