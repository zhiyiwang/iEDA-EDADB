"""Untimed DuckDB storage block gate. --preflight verifies only the accepted inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from pin_batch import check_product as pin
from core_nested.storage import Oracle

BASE = pin.HERE/"results/check/manifest.json"
BASE_SHA = "3479b6d2703d62e8c2c5fbd09580d11fb91c23639efef9978c5fba4d235ab546"
DEFAULT = 262144
FINAL_BINARY = Path("/tmp/storage-block-duck-v2/iEDA")
FINAL_GATE = Path("/tmp/storage-block-check-v2")
STARTUP_BINARY = Path("/tmp/start-one-duck-final/iEDA")
STARTUP_GATE = Path("/tmp/start-one-check-final")
BLOCK_SQL = ("SELECT to_json(struct_pack(block_size:=block_size,total_blocks:=total_blocks,"
             "used_blocks:=used_blocks,free_blocks:=free_blocks)) FROM pragma_database_size() WHERE database_name='disk'")


def block_info(args, cpu, path, expected):
    line, = Oracle(args.cli, cpu, disk=path).query(BLOCK_SQL)
    row = json.loads(line)
    pin.require(row["block_size"] == expected and row["total_blocks"] >= row["used_blocks"] > 0,
                f"{path}: expected {expected}-byte blocks, observed {row}")
    return row


def stable_db(row):
    result = pin.locked(row)
    pin.require(not Path(result["path"]+".wal").exists(), "Unpinned WAL: "+result["path"])
    return result


def private_db(row, folder):
    stable_db(row)
    copy = folder/"existing-default.db"
    shutil.copyfile(row["path"], copy)
    pin.fingerprint(copy, row["sha256"])
    return copy


def product(args, cpu, binary, mode, folder, label, source, db, *, probe=False, fail=None, startup_observer=None):
    env = pin.clean_env()
    env.pop("PB_FAIL_LEAF", None)
    env.update(INPUT_DEF=str(source), OUTPUT_DEF=str(folder/(label+".def")), EDADB_DB_PATH=str(db), PB_MODE=mode)
    if binary == args.candidate:
        env.update(args.candidate_env)
    if mode == "write":
        pin.require(not db.exists(), f"Write requires a fresh path: {db}")
        env["EDADB_DUCKDB_NESTED_ROOT"] = pin.NET
    if probe or fail:
        env["LD_PRELOAD"] = str(args.probe)
    if startup_observer:
        env["LD_PRELOAD"] = str(startup_observer)
    if fail:
        env["PB_FAIL_LEAF"] = str(fail)
    log = folder/(label+".log")
    with log.open("x") as stream:
        proc = subprocess.run(["taskset","-c",str(cpu),binary,"-script",pin.HERE/"check.tcl"], cwd=folder,
                              env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=600)
    content = log.read_text(errors="replace")
    lines = content.splitlines()
    config = lines.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") == 1
    if fail:
        ok = (proc.returncode > 0 and "PB_OK" not in lines and "PB injected after successful Pin rect flush" in content
              and re.search(r'while executing\s+"edadb_write -edadb_db_path', content))
    else:
        ok = proc.returncode == 0 and lines.count("PB_OK") == 1
    errors = [line for line in lines if re.search("error|exception|failed|exceed|too large|block size", line, re.I)]
    pin.require(config and ok, f"{log} exit={proc.returncode}: {'; '.join(errors[-6:])}")
    return proc.returncode


def load_oracles(args, report):
    pin.fingerprint(BASE, BASE_SHA)
    pin.fingerprint(pin.OUT/"manifest.json", BASE_SHA)
    previous = json.loads(BASE.read_bytes())
    ids = previous["identity"]
    pin.require(previous["status"] == "PASS" and len(previous["cases"]) == 16 and
                previous["cases"].keys() == previous["cache"].keys(), "Invalid Pin gate")
    report["control_sha256"] = pin.fingerprint(args.control, previous["candidate_sha256"])["sha256"]
    args.cli = Path(pin.locked(ids["cli"])["path"])
    args.graph = Path(pin.locked(ids["graph"])["path"])
    args.probe = Path(pin.locked(ids["probe"])["path"])
    for row in ids["drivers_lefs"] + ids["scripts"]:
        pin.locked(row)
    args.lefs = pin.lefs()
    pin.require(set(args.lefs) == {Path(row["path"]) for row in ids["drivers_lefs"]
                if Path(row["path"]).suffix in {".lef",".tlef"}}, "LEF set changed")
    report.update(pin_gate=pin.fingerprint(BASE, BASE_SHA), runner=pin.fingerprint(Path(__file__).resolve()),
                  control=str(args.control), control_build=pin.locked(ids["candidate_build"]),
                  cli=ids["cli"], graph=ids["graph"], probe=ids["probe"], block_query=BLOCK_SQL,
                  diff_columns=previous["diff_columns"])
    for name, case in previous["cases"].items():
        oracle = previous["cache"][name]
        pin.require(case["status"] == "PASS" and case["graph"] == oracle["native_graph"], name)
        for field in ("source","native","native_graph_log","graph_def"):
            pin.locked(oracle[field])
        stable_db(case["database"])
        pin.locked(case["write_log"])
    for fault in previous["rollback"].values():
        for field in ("source","native","fault_log"):
            pin.locked(fault[field])
        stable_db(fault["fresh_path_retry"]["database"])
    return previous


def reader(args, cpu, binary, folder, label, source, db, expected):
    product(args, cpu, binary, "read", folder, label, source, db)
    return pin.fingerprint(folder/(label+".def"), expected)


def check_case(args, name, previous, cpu, folder, record):
    oracle, old = previous["cache"][name], previous["cases"][name]
    source, expected = Path(oracle["source"]["path"]), oracle["native"]["sha256"]
    reference = private_db(old["database"], folder)
    record.update(source=oracle["source"], native_def=oracle["native"], default_database=old["database"],
                  default_blocks=block_info(args, cpu, reference, DEFAULT))
    if args.preflight:
        return
    errors = []
    try:
        record["new_reads_default"] = reader(args, cpu, args.candidate, folder, "new-reads-default", source, reference, expected)
        record["existing_after_read"] = block_info(args, cpu, reference, DEFAULT)
        stable_db(dict(path=str(reference), sha256=old["database"]["sha256"]))
    except Exception as error:
        record["default_read_error"] = str(error)
        errors.append(str(error))
    new = folder/"candidate.db"
    product(args, cpu, args.candidate, "write", folder, "new-write", source, new)
    record["new_blocks"] = block_info(args, cpu, new, args.block_size)
    for binary, label in ((args.control,"old-reads-new"), (args.candidate,"new-reads-new")):
        try:
            record[label] = reader(args, cpu, binary, folder, label, source, new, expected)
        except Exception as error:
            errors.append(str(error))
    record["database"] = pin.fingerprint(new)
    record["graph"] = pin.run_graph(args, folder, "candidate", source, expected, cpu)
    pin.require(record["graph"] == oracle["native_graph"], f"Native and restored object graph differ: {name}")
    pin.audit_pair(args, cpu, reference, new, record)
    probed = folder/"probed.db"
    product(args, cpu, args.candidate, "write", folder, "probed-write", source, probed, probe=True)
    record["probed_blocks"] = block_info(args,cpu,probed,args.block_size)
    before = pin.events(Path(old["write_log"]["path"]), "PB_FLUSH")
    after = pin.events(folder/"probed-write.log", "PB_FLUSH")
    pin.require(after == before and pin.totals(after) == {table: row[1] for table,row in record["tables"].items() if row[1]},
                f"Physical block change altered logical flushes: {name}")
    pin.require(not errors, "; ".join(errors))


def check_fault(args, name, previous, cpu, folder, record):
    old = previous["rollback"][name]
    source, expected = Path(old["source"]["path"]), old["native"]["sha256"]
    reference = private_db(old["fresh_path_retry"]["database"], folder)
    record.update(source=old["source"], native_def=old["native"], default_database=old["fresh_path_retry"]["database"],
                  default_blocks=block_info(args, cpu, reference, DEFAULT))
    if args.preflight:
        return
    failed, retry = folder/"failed.db", folder/"retry.db"
    batch = 2 if name == "fault-second-batch" else 1
    record["exit_code"] = product(args, cpu, args.candidate, "write", folder, "fault", source, failed, fail=batch)
    actual = pin.events(folder/"fault.log", "PB_FLUSH")
    pin.require(actual == pin.events(Path(old["fault_log"]["path"]), "PB_FLUSH"),
                "Fault did not follow the accepted Instance and Pin flush prefix")
    record.update(completed_pin_batches=old["completed_pin_batches"], physical_pin_rows_before_throw=old["physical_pin_rows_before_throw"],
                  fault_log=pin.fingerprint(folder/"fault.log"), failed_blocks=block_info(args, cpu, failed, args.block_size))
    pin.audit_pair(args, cpu, reference, failed, record, empty=True)
    record["failed_database"] = pin.fingerprint(failed)
    recovered = record["fresh_path_retry"] = {}
    product(args, cpu, args.candidate, "write", folder, "retry-write", source, retry, probe=True)
    recovered["blocks"] = block_info(args, cpu, retry, args.block_size)
    recovered["ordered_def"] = reader(args, cpu, args.candidate, folder, "retry-read", source, retry, expected)
    recovered["pin_flush_sequence"] = [list(row) for row in pin.events(folder/"retry-write.log","PB_FLUSH") if row[0] in pin.PATHS]
    pin.require(recovered["pin_flush_sequence"] == old["fresh_path_retry"]["pin_flush_sequence"], "Retry lost a batch")
    pin.audit_pair(args, cpu, reference, retry, recovered)
    recovered["database"] = pin.fingerprint(retry)


def candidate_build(args, expected_control):
    metadata = args.candidate.parent/"build.json"
    build = json.loads(metadata.read_bytes())
    result = pin.fingerprint(args.candidate, args.candidate_sha256 or build["binary_sha256"])
    pin.require(build["engine"] == "duckdb" and build["reference_sha256"] == expected_control and
                result["sha256"] == build["binary_sha256"] != expected_control, "Candidate build mismatch")
    return result, pin.fingerprint(metadata)


def observe_startup(args, out, previous, cpus):
    folder = out/"startup-observer"
    folder.mkdir()
    observer = folder/"observer.so"
    source = HERE/"check_threads.cpp"
    subprocess.run(["g++-10","-std=c++17","-O1","-shared","-fPIC","-I"+str(pin.DUCK),source,
                    "-ldl","-o",observer], check=True)
    case = previous["cache"]["pin_branches"]
    db = private_db(previous["cases"]["pin_branches"]["database"],folder)
    evidence = dict(source=pin.fingerprint(source), observer=pin.fingerprint(observer), before_set={})
    affinity = ",".join(map(str,cpus[:2]))
    for label, binary in (("control",args.control),("candidate",args.candidate)):
        product(args,affinity,binary,"read",folder,label,Path(case["source"]["path"]),db,startup_observer=observer)
        log = folder/(label+".log")
        matches = re.findall(r"^BLOCK_CHECK_BEFORE_SET\t(\d+)$",log.read_text(errors="replace"),re.M)
        pin.require(len(matches) == 1, f"Missing startup setting observation: {log}")
        evidence["before_set"][label] = int(matches[0])
        evidence[label] = dict(log=pin.fingerprint(log),ordered_def=pin.fingerprint(folder/(label+".def"),case["native"]["sha256"]))
    pin.require(evidence["before_set"]["candidate"] == args.startup_threads, "Wrong engine thread count before adapter SET")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=STARTUP_BINARY)
    parser.add_argument("--control", type=Path, default=pin.CANDIDATE)
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--block-size", type=int)
    parser.add_argument("--unset-block-size", action="store_true", help="leave the core block setting unset; expect 262144 bytes")
    parser.add_argument("--startup-threads","--core-threads", type=int, choices=[1])
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1,9), default=8)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    args.control, args.candidate = args.control.resolve(), args.candidate.resolve()
    if args.candidate == STARTUP_BINARY:
        pin.require(args.block_size in (None,DEFAULT), "Never set a custom block size on the thread-only final product")
        args.unset_block_size = True
        args.startup_threads = 1
    if args.block_size is None:
        args.block_size = DEFAULT if args.unset_block_size else 65536
    out = (args.out or (Path("/tmp/storage-block-preflight-v2") if args.preflight else
                        STARTUP_GATE if args.startup_threads else FINAL_GATE)).resolve()
    pin.require(Path("/tmp") in out.parents and args.block_size > 0 and (not args.unset_block_size or args.block_size == DEFAULT),
                "Invalid output or block-size expectation")
    args.candidate_env = {} if args.unset_block_size else {"EDADB_DUCKDB_BLOCK_SIZE":str(args.block_size)}
    if args.startup_threads:
        args.candidate_env["EDADB_DUCKDB_THREADS"] = str(args.startup_threads)
    if out == FINAL_GATE:
        pin.require(not args.preflight and args.candidate == FINAL_BINARY and args.block_size == 65536 and not args.startup_threads,
                    "Reserved for the final v2 product with 65536-byte blocks")
    if out == STARTUP_GATE:
        pin.require(not args.preflight and args.candidate == STARTUP_BINARY and args.unset_block_size and args.startup_threads == 1,
                    "Reserved for the standalone startup-thread product and unchanged default blocks")
    out.mkdir()
    report = dict(phase="preflight" if args.preflight else "check", status="RUNNING", cases={}, rollback={},
                  block_size=args.block_size, default_block_size=DEFAULT, jobs=args.jobs, physical_setting="EDADB_DUCKDB_BLOCK_SIZE",
                  startup_threads=args.startup_threads,candidate_env=args.candidate_env)
    manifest = out/"manifest.json"
    pin.save(manifest, report)
    try:
        previous = load_oracles(args, report)
        if not args.preflight:
            report["candidate"], report["candidate_build"] = candidate_build(args, report["control_sha256"])
            report["candidate_sha256"] = report["candidate"]["sha256"]
        cpus = sorted(os.sched_getaffinity(0))
        work = [("rollback", name, check_fault) for name in previous["rollback"]] + [
                ("cases", name, check_case) for name in previous["cases"]]
        with ThreadPoolExecutor(args.jobs) as pool:
            tasks = {}
            for index, (section,name,check) in enumerate(work):
                folder = out/name
                folder.mkdir()
                cpu = cpus[index % min(len(cpus),args.jobs)]
                record = dict(cpu=cpu)
                tasks[pool.submit(check,args,name,previous,cpu,folder,record)] = section,name,record
            for task in as_completed(tasks):
                section, name, record = tasks[task]
                try:
                    task.result()
                    record["status"] = "READY" if args.preflight else "PASS"
                except Exception as error:
                    record.update(status="FAIL", error=str(error), artifacts=str(out/name))
                report[section][name] = record
                print(name, record["status"], record.get("error",""), flush=True)
                pin.save(manifest, report)
        failed = [name for section in ("cases","rollback") for name,row in report[section].items() if row["status"] == "FAIL"]
        if args.startup_threads and not args.preflight:
            report["startup_check"] = observe_startup(args,out,previous,cpus)
        pin.require(not failed, f"Counterexamples retained under {out}: {failed}")
        if not args.preflight:
            pin.require(candidate_build(args,report["control_sha256"]) == (report["candidate"],report["candidate_build"]),
                        "Candidate changed during check")
            pin.fingerprint(args.control,report["control_sha256"])
        report["status"] = "PREFLIGHT_ONLY" if args.preflight else "PASS"
    except Exception as error:
        report.update(status="FAIL", error=str(error))
        raise
    finally:
        pin.save(manifest, report)
        print(report["status"], manifest, flush=True)


if __name__ == "__main__":
    main()
