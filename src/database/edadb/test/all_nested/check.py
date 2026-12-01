"""Untimed product acceptance; all product calls run in fresh processes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from pin_batch import check_product as pin
from check_catalog import audit, inventory, oracle

REFERENCE = Path("/tmp/start-one-check-final/manifest.json")
REFERENCE_SHA = "f8db334849656f3915173086117d76e3a1bb7ee7e8d2dd6dd9cbca7f27d747f2"
ROOTS = ("iDesign", "iDieSD", "iRow", "iTrackGridSD", "iGCellGrid", "iVia", "iRegion",
         "iInstSD", "iPinSD", "iBlockageSD", "iSlotSD", "iGroupSD", "iFillSD", "iSpecNetSD", "iNetSD")
SCALARS = {"iDesign", "iRow", "iGCellGrid", "iInstSD"}
COLLECTIONS = tuple(root for root in ROOTS if root not in SCALARS)
LOCKS = ("pin-batch", "net-window-pairs", "all-nested-snapshot")
CASES = ("design_fields", "die_polygon", "default_ipl", "grid_branches", "grid_branches",
         "via_branches", "group_branches", "instance_branches", "pin_branches", "aux_optional",
         "aux_optional", "group_branches", "aux_optional", "special_net_branches", "net_branches")
SESSION = "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1"
PROBE = Path("/tmp/nested-inline-check-v2/fault.so")
PROBE_SHA = "b2312d2fb7962846d485a9a17be5b0037be05463df88a6c3c924b17445a4b02b"


def process(args, folder, label, command, env, marker, record):
    log = folder / (label + ".log")
    with log.open("x") as stream:
        cpus = sorted(os.sched_getaffinity(0))
        cpu = cpus[sum(folder.name.encode()) % len(cpus)]
        proc = subprocess.run(["taskset", "-c", str(cpu), *command], cwd=folder, env=env,
                              stdout=stream, stderr=subprocess.STDOUT, timeout=300)
    lines = log.read_text(errors="replace").splitlines()
    record[label] = dict(exit=proc.returncode, markers=lines.count(marker), log=pin.fingerprint(log),
                         errors=[line[:500] for line in lines if re.search(
                             r"unsupported|not supported|failed|exception|error|what\(\)|terminate", line, re.I)][-12:])
    return lines


def product(args, folder, label, mode, source, db, record, extra=None, success=True):
    env = environment()
    env.update(PB_MODE=mode, INPUT_DEF=str(source), EDADB_DB_PATH=str(db), OUTPUT_DEF=str(folder/(label+".def")))
    env.update(extra or {})
    lines = process(args, folder, label, [args.binary, "-script", pin.HERE/"check.tcl"], env, "PB_OK", record)
    observed = record[label]
    if success:
        pin.require(observed["exit"] == 0 and observed["markers"] == 1, f"{label}: {observed}")
    if success:
        pin.require(lines.count(SESSION) == 1, f"{label}: missing DuckDB connection")
    return lines


def environment():
    env = pin.clean_env()
    for key in ("NI_FAIL_PIN_FLUSH", "EDADB_DUCKDB_NESTED_ROOT", "IEDA_EDADB_SNAPSHOT_TXN", "LD_PRELOAD"):
        env.pop(key, None)
    env["EDADB_DUCKDB_THREADS"] = "1"
    return env


def graph(args, folder, label, source, db, record, expected, extra=None):
    env = environment()
    env.update(extra or {})
    export = folder/(label+".def")
    lines = process(args, folder, label, [args.graph, db, source, export, *args.lefs], env, "GRAPH PASS", record)
    observed = record[label]
    pin.require(observed["exit"] == 0 and observed["markers"] == 1, f"{label}: {observed}")
    trace = [line for line in lines if line.startswith(("BACKLINK\t", "VIRTUAL\t"))]
    value = dict(trace_sha256=hashlib.sha256(("\n".join(trace)+"\n").encode()).hexdigest(),
                 backlinks=sum(line.startswith("BACKLINK\t") for line in trace),
                 virtual=sum(line.startswith("VIRTUAL\t") for line in trace), export_sha256=pin.fingerprint(export)["sha256"])
    observed["oracle"] = value
    pin.require(value["backlinks"] and (expected is None or value == expected), f"{label}: native graph mismatch")
    return value


def trial(args, folder, case, selector, txn, record):
    source = Path(pin.locked(case["source"])["path"])
    expected = pin.locked(case["native_def"])["sha256"]
    db = folder/"candidate.db"
    extra = {}
    if selector is not None:
        extra["EDADB_DUCKDB_NESTED_ROOT"] = selector
    if txn:
        extra["IEDA_EDADB_SNAPSHOT_TXN"] = txn
    record.update(source=case["source"], native_sha256=expected, write_env=extra)
    product(args, folder, "write", "write", source, db, record, extra)
    record["catalog"] = inventory(args.cli, db)
    errors = []
    if args.phase == "candidate":
        try:
            old = Path(pin.locked(case["default_database"])["path"])
            pin.require(not Path(str(old)+".wal").exists(), "unexpected baseline WAL")
            audit(args.cli, db, old, ROOTS, COLLECTIONS, record)
        except Exception as error:
            errors.append("catalog: "+str(error))
    for mode in ("ordered", "lookup"):
        try:
            product(args, folder, mode, "read", source, db, record, {"IEDA_EDADB_READ_MODE": mode})
            record[mode]["def"] = pin.fingerprint(folder/(mode+".def"), expected)
        except Exception as error:
            errors.append(str(error))
    try:
        graph(args, folder, "graph", source, db, record, case["graph"])
    except Exception as error:
        errors.append(str(error))
    pin.require(not errors, "; ".join(errors))


def rollback(args, folder, case, selector, txn, record):
    source = Path(pin.locked(case["source"])["path"])
    record["source"] = case["source"]
    db = folder/"failed.db"
    flush = 2 if txn == "single" else 1
    extra = dict(LD_PRELOAD=str(PROBE), NI_FAIL_PIN_FLUSH=str(flush), EDADB_STAGE_TIMING="1")
    if txn:
        extra["IEDA_EDADB_SNAPSHOT_TXN"] = txn
    lines = product(args, folder, "fault", "write", source, db, record, extra, success=False)
    record["write_env"] = extra
    require_fault = "NI injected after successful nested Pin root flush"
    trace = pin.events(folder/"fault.log", "NI_FLUSH")
    completed = [count for table, count in trace if table == "iPinSD"]
    instances = sum(count for table, count in trace if table == "iInstSD")
    pin.require(record["fault"]["exit"] > 0 and not record["fault"]["markers"] and lines.count(SESSION) == 1
                and any(require_fault in line for line in lines) and trace[-1][0] == "iPinSD"
                and instances == pin.def_count(source, "COMPONENTS") > 0 and len(completed) == flush
                and re.search(r'while executing\s+"edadb_write -edadb_db_path', "\n".join(lines)),
                f"failure did not occur after requested flush: {folder}")
    record.update(prior_instances=instances, completed_pin_flushes=completed)
    details = [line.split("\t")[2] for line in lines if line.startswith("EDADB_DETAIL\twrite\t")]
    pin.require(details.count("schema.begin") == details.count("adapter.transaction.rollback") == 1
                and details.count("schema.commit") == details.count("adapter.transaction.begin") == int(txn == "split"),
                "unexpected transaction boundaries")
    pin.require(not Path(str(db)+".wal").exists(), "fault left a WAL")
    query = oracle(args.cli, failed=db) if db.exists() else None
    schema = query.schema("failed") if query else {}
    counts = {key:int(value) for key, value in query.counts("failed", schema).items()} if schema else {}
    record.update(file_after_fault=db.exists(), tables_after_fault=counts)
    if txn == "split":
        pin.require(set(counts) == set(ROOTS) and not any(counts.values()), f"split retained data/wrong schema: {counts}")
    else:
        pin.require(not schema, f"single published partial schema: {counts}")
    retry = folder/"retry.db"
    retry_env = {"LD_PRELOAD": str(PROBE)}
    if txn:
        retry_env["IEDA_EDADB_SNAPSHOT_TXN"] = txn
    product(args, folder, "retry-write", "write", source, retry, record, retry_env)
    good = pin.events(folder/"retry-write.log", "NI_FLUSH")
    batches = [count for table, count in good if table == "iPinSD"]
    pin.require(good[:len(trace)] == trace and sum(batches) == pin.def_count(source, "PINS"),
                "retry did not traverse the same successful flush prefix")
    record["retry_pin_flushes"] = batches
    product(args, folder, "retry-read", "read", source, retry, record)
    record["retry_def"] = pin.fingerprint(folder/"retry-read.def", case["native_def"]["sha256"])


def compatibility(args, folder, case, selector, txn, record):
    source = Path(pin.locked(case["source"])["path"])
    control = Path("/tmp/nested-check-v4")/record["fixture"]/"rel.db"
    expected = []
    if selector == "v2":
        control = Path("/tmp/nested-inline-check-v2")/record["fixture"]/"net-pin.db"
        expected = ["iNetSD", "iPinSD"]
    pin.require(not Path(str(control)+".wal").exists(), "unexpected legacy WAL")
    record["source_db"] = pin.fingerprint(control)
    db = folder/"old.db"
    shutil.copyfile(control, db)
    catalog = record["catalog"] = inventory(args.cli, db)
    pin.require(set(catalog["payloads"]) == set(expected) and len(catalog["tables"]) == (31 if expected else 41),
                "wrong legacy fixture layout")
    for mode in ("ordered", "lookup"):
        product(args, folder, mode, "read", source, db, record, {"IEDA_EDADB_READ_MODE": mode})
        record[mode]["def"] = pin.fingerprint(folder/(mode+".def"), case["native_def"]["sha256"])
    graph(args, folder, "graph", source, db, record, case["graph"])
    record["unchanged"] = pin.fingerprint(db, record["source_db"]["sha256"])


def multirect(args, folder, case, selector, txn, record):
    gate = Path("/tmp/nested-inline-check-v2/manifest.json")
    pin.fingerprint(gate, "9464db6328c2b4cb27f17927f6cc10690b30c1bc0d5c26b5b84a24194bb7e862")
    earlier = json.loads(gate.read_bytes())["extra"]["multi-rect"]
    source = Path(pin.locked(earlier["source"])["path"])
    db = folder/"seed.db"
    extra = {"PATHS_MULTI_RECT": "1"}
    native = graph(args, folder, "seed", source, "native", record, earlier["native"], {**extra, "PATHS_SEED_DB": str(db)})
    for mode in ("ordered", "lookup"):
        graph(args, folder, mode, source, db, record, native, {**extra, "IEDA_EDADB_READ_MODE": mode})
    query = oracle(args.cli, candidate=db)
    counts = query.query("SELECT count(*) FROM candidate.iPinSD WHERE _pin_name_sd='ni_pin_without_geometry' "
                         'AND len(__edadb_children_v1."_io_term_sd._port_list_sd")=0')
    pin.require(counts == ["1"], "missing non-null empty Port list")
    record["non_null_empty_port_count"] = int(counts[0])


def protection(args, folder, case, selector, txn, record):
    source = Path(pin.locked(case["source"])["path"])
    db = folder/"original.db"
    baseline = Path(pin.locked(case["default_database"])["path"])
    pin.require(not Path(str(baseline)+".wal").exists(), "unpinned reference WAL")
    shutil.copyfile(baseline, db)
    record["before"] = pin.fingerprint(db, case["default_database"]["sha256"])
    env = {"IEDA_EDADB_SNAPSHOT_TXN": "single"}
    if selector in ("existing", "symlink"):
        target = db
        if selector == "symlink":
            target = folder/"alias.db"
            target.symlink_to(db)
        lines = product(args, folder, "reject", "write", source, target, record, env, success=False)
        pin.require(record["reject"]["exit"] > 0 and not record["reject"]["markers"] and
                    any("requires a new database path" in line for line in lines) and SESSION not in lines,
                    "not rejected before opening database")
        pin.require(selector != "symlink" or target.readlink() == db, "symlink replaced")
        product(args, folder, "old-read", "read", source, db, record)
        graph(args, folder, "old-graph", source, db, record, case["graph"])
        export = folder/"old-read.def"
    else:
        env.update(OWNER_TEST=selector, INPUT_DEF=str(source), OUTPUT_DEF=str(folder/"borrow.def"),
                   EDADB_DB_PATH=str(db), EDADB_STAGE_TIMING="1", LD_PRELOAD=str(PROBE))
        lines = process(args, folder, "borrow", [args.binary, "-script", HERE/"check_borrow.tcl"],
                        {**environment(), **env}, "OWNER_OK", record)
        count = 3 if selector == "memory" else 1
        pin.require(record["borrow"]["exit"] == 0 and record["borrow"]["markers"] == 1,
                    f"borrowed {selector} failed")
        commits = [line for line in lines if line.startswith("EDADB_DETAIL\twrite\tschema.commit\t")]
        pin.require(len(commits) == count, "borrowed path did not use split schema commit")
        if selector == "memory":
            pin.require(any("NI injected after successful nested Pin root flush" in line for line in lines)
                        and "BORROWED_MEMORY_KEY_RETAINED" in lines and any("duplicate key" in line.lower() for line in lines),
                        "expected injected Pin fault, successful retry, then retained design primary key")
        else:
            pin.require("BORROWED_FILE_STILL_OPEN" in lines and any("duplicate key" in line.lower() for line in lines),
                        "expected duplicate key and surviving caller file")
        record["schema_commits"] = len(commits)
        export = folder/"borrow.def"
        if selector == "file":
            product(args, folder, "reopened", "read", source, db, record)
            record["reopened_export"] = pin.fingerprint(folder/"reopened.def", case["native_def"]["sha256"])
    record["export"] = pin.fingerprint(export, case["native_def"]["sha256"])
    pin.require(not Path(str(db)+".wal").exists(), "private source left with WAL")
    record["after"] = pin.fingerprint(db)
    if selector in ("existing", "symlink", "memory"):
        pin.require(record["after"] == record["before"], "original file changed")
    else:
        compare = oracle(args.cli, before=baseline, after=db)
        schema = compare.schema("before")
        pin.require(schema == compare.schema("after"), "borrowed schema changed")
        counts = compare.differences({name: [f'SELECT * FROM {alias}."{name}"' for alias in ("before", "after")]
                                      for name in schema})
        pin.require(counts.keys() == schema.keys() and all(not any(values[2:]) for values in counts.values()),
                    "borrowed source lost or gained rows")
        record["source_rows_checked"] = {name: values[0] for name, values in counts.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("preflight", "candidate"))
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--out", type=Path, help="new scratch directory under /tmp")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    args.binary = (args.binary or Path("/tmp") / (
        "nested-inline-duck-v2" if args.phase == "preflight" else "all-nested-snapshot-v1") / "iEDA").resolve(strict=True)
    args.graph = args.binary.with_name("graph")
    with ExitStack() as stack:
        for name in LOCKS:
            lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.out:
            out = args.out.resolve()
            pin.require(Path("/tmp") in out.parents, "use a new /tmp directory")
            out.mkdir()
        else:
            out = Path(tempfile.mkdtemp(prefix="all-nested-"+args.phase+"-"))
        ref = pin.fingerprint(REFERENCE, REFERENCE_SHA)
        baseline = json.loads(REFERENCE.read_bytes())
        args.cli = Path(pin.locked(baseline["cli"])["path"])
        args.lefs = pin.lefs()
        build = args.binary.with_name("build.json")
        identity = json.loads(build.read_bytes())
        report = dict(phase=args.phase, status="RUNNING", locks=LOCKS, reference=ref, build=pin.fingerprint(build),
                      binary=pin.fingerprint(args.binary, identity["binary_sha256"]),
                      graph=pin.fingerprint(args.graph, identity["graph_sha256"]), cases={})
        report.update(scripts=[pin.fingerprint(path) for path in (HERE/"check.py", HERE/"check_catalog.py",
                      HERE/"check_borrow.tcl", pin.HERE/"check.tcl", HERE.parent/"ordered_paths/graph.cpp")],
                      lefs=[pin.fingerprint(path) for path in args.lefs], cli=pin.locked(baseline["cli"]))
        work = []
        if args.phase == "preflight":
            for name in ("filler", "aux_optional", "via_branches"):
                for label, roots in (("all", ROOTS), ("collections", COLLECTIONS)):
                    work.append((label+"-"+name, name, ",".join(roots), None))
            work.extend((root, case, root, None) for root, case in zip(ROOTS, CASES))
        else:
            first = ("filler", "via_branches")
            report["fault_probe"] = pin.fingerprint(PROBE, PROBE_SHA)
            work.extend((name, name, None, None) for name in first)
            work.extend(("rollback-"+(txn or "default"), "fault-second-batch" if txn == "single" else "default_ipl",
                         None, txn) for txn in (None, "single", "split"))
            work.extend(("protect-"+kind, "design_fields", kind, None) for kind in ("existing", "symlink", "memory", "file"))
            work.extend((name, name, None, None) for name in baseline["cases"] if name not in first)
            work.extend(("legacy-"+layout, "via_branches", layout, None) for layout in ("relational", "v2"))
            work.append(("multi-rect", "default_ipl", None, None))
        print(out, flush=True)
        with ThreadPoolExecutor(args.jobs) as pool:
            tasks = {}
            for label, case, selector, txn in work:
                folder = out/label
                folder.mkdir()
                row = dict(fixture=case)
                check = {"rollback": rollback, "protect": protection, "legacy": compatibility,
                         "multi": multirect}.get(label.split("-")[0], trial)
                data = baseline["cases"].get(case) or baseline["rollback"][case]
                tasks[pool.submit(check, args, folder, data, selector, txn, row)] = label, row
            for future in as_completed(tasks):
                label, row = tasks[future]
                try:
                    future.result()
                    row["status"] = "PASS"
                except Exception as error:
                    row.update(status="FAIL", error=str(error))
                print(label, row["status"], flush=True)
                report["cases"][label] = row
                pin.save(out/"manifest.json", report)
        for artifact in (report["binary"], report["graph"], report["build"], *report["scripts"]):
            pin.locked(artifact)
        report["status"] = "PASS" if all(row["status"] == "PASS" for row in report["cases"].values()) else "FAIL"
        pin.save(out/"manifest.json", report)
        return report["status"] != "PASS"


if __name__ == "__main__":
    sys.exit(main())
