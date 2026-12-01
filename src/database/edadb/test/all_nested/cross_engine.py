"""Run one locked, hot, counterbalanced production comparison. Without --go only preflight."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime
import fcntl
import filecmp
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
import bench
from bench import barrier, clock, common, require, storage

HERE = bench.HERE
GATE = Path("/tmp/all-nested-candidate-check-v3/manifest.json")
PRIOR = HERE / "results/bench-timing-v1-b4/manifest.json"
CONTROLS = HERE.parent / "core_nested/results/manifest.json"
ROLES = ("duckdb", "sqlite", "native")
BLOCKS = 4
SQLITE_DDL = "a1ac53ab4978518e9f0d7ef83144e0e87ccbb4c16bb8f322fb8d87aab6bb105f"


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def identity():
    common.fingerprint(PRIOR, "20b58f5a23cbc75dbe14d44177d9838106a8c292f1eee3c32f495cf44ea72d63")
    prior = json.loads(PRIOR.read_bytes())
    common.fingerprint(GATE, prior["gate"]["sha256"])
    info = bench.identity(SimpleNamespace(gate=GATE, verified_sha256=prior["binary"]["sha256"], mode="timing"),
                          bench.workloads())
    controls = common.fingerprint(CONTROLS, "d4ecc6ae2d147d20c97166fa6d02664ab0c595225c572ae88cde89ffa963441c")
    history = json.loads(CONTROLS.read_bytes())
    require(history["phase"] == "timing" and history["status"] == prior["status"] == "PASS", "Unaccepted products")
    products = {"duckdb": info["binary"]}
    for role in ROLES[1:]:
        item = history["identity"]["binaries"][role]
        products[role] = common.fingerprint(Path(item["path"]), item["sha256"])
    probe = prior["probes"][0]
    return dict(**info, controls=controls, prior=common.fingerprint(PRIOR), products=products,
                probe=common.fingerprint(Path(probe["path"]), probe["sha256"]), runner=common.fingerprint(Path(__file__).resolve()))


def drivers(raw):
    database = clock.completion_driver(common.TCL.read_text())
    native = database
    for op, cmd in (("write", "def_save -path $::env(OUTPUT_DEF)"), ("read", "def_init -path $::env(INPUT_DEF)")):
        native, edits = re.subn(r"    time_command edadb_" + op + r" \[list edadb_[^\]]+\]",
                                f"    time_command native_def_{op} [list {cmd}]", native)
        require(edits == 1, "Unexpected benchmark Tcl")
    for name, body in (("database", database), ("native", native)):
        (raw / (name + ".tcl")).write_text(body)


def route_order(block, fixture):
    offset = max(0, block - 1) // 2
    roles = ROLES[offset:] + ROLES[:offset]
    return roles[::-1] if (block % 2 == 0) != (fixture == "routed_irt") else roles


def elapsed(folder, role, op, label):
    log = folder / (label + ".log")
    if role == "duckdb":
        return common.parse(log, op, False)[0]
    name = ("native_def_" if role == "native" else "edadb_") + op
    metrics = [line for line in log.read_text(errors="replace").splitlines() if line.startswith("EDADB_PERF")]
    match = re.fullmatch(r"EDADB_PERF\t" + name + r"\t([1-9]\d*)", metrics[0]) if len(metrics) == 1 else None
    require(match, f"Bad command receipt: {log}")
    return int(match[1]) / 1000


def clean(db, fresh=False):
    require(all(not os.path.lexists(str(db) + suffix) for suffix in (".wal", "-wal", "-shm", "-journal")),
            f"Unexpected sidecar: {db}")
    if fresh:
        require(not os.path.lexists(db), f"Refusing existing destination: {db}")
    else:
        require(not db.is_symlink() and db.is_file() and db.stat().st_size > 0, f"Missing closed DB: {db}")


def verify(info, source, role, folder, cpu, native):
    db = folder / "design.db"
    clean(db)
    env = bench.environment(folder, source, "read")
    with (folder / "verify.log").open("xb") as log:
        subprocess.run(["taskset", "-c", str(cpu), info["products"][role]["path"], "-script", common.TCL],
                       cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)
    elapsed(folder, role, "read", "verify")
    clean(db)
    export = folder / "export.def"
    digest = common.fingerprint(export, source["native_export_sha256"])
    require(filecmp.cmp(export, native, shallow=False), f"Not this block's native DEF: {export}")
    if role == "duckdb":
        schema = storage.Oracle(info["sql_cli"]["path"], cpu, stored=db).schema("stored")
        receipt = bench.layout_receipt(schema, "all")
    else:
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
            ddl = list(conn.execute("select type,name,sql from sqlite_master order by type,name"))
            digest_ddl = hashlib.sha256(json.dumps(ddl, separators=(",", ":")).encode()).hexdigest()
            require(digest_ddl == SQLITE_DDL and not list(conn.execute("pragma foreign_key_check"))
                    and list(conn.execute("pragma quick_check")) == [("ok",)], f"Wrong SQLite layout or integrity: {db}")
            receipt = dict(table_count=sum(row[0] == "table" for row in ddl), sqlite_master_sha256=digest_ddl)
    return dict(export=digest, layout=receipt, bytes=db.stat().st_size, path=str(db))


def measure(info, raw, out, block, fixture, cpus):
    source = info["inputs"][fixture]
    order = route_order(block, fixture)
    folders = {role: raw / f"{block}-{fixture}-{role}" for role in order}
    for folder in folders.values():
        folder.mkdir(mode=0o700)
        clean(folder / "design.db", fresh=True)
    files = [Path(item["path"]) for item in info["drivers"] if Path(item["path"]).suffix in (".lef", ".tlef")]
    files.append(Path(source["path"]))
    rows = []
    for op in ("write", "read"):
        clock.prewarm(files + ([folders[role] / "design.db" for role in ROLES[:2]] if op == "read" else []))
        jobs = []
        for role, cpu in zip(order, cpus, strict=True):
            folder = folders[role]
            if role == "duckdb" and op == "write":
                env = bench.environment(folder, source, op, "all", "single", 1, info["probe"]["path"])
            else:
                env = bench.environment(folder, source, "read")
                env["PERF_MODE"] = op
            env.update(CROSS_PRODUCT=info["products"][role]["path"],
                       CROSS_DRIVER=str(raw / ("native.tcl" if role == "native" else "database.tcl")))
            jobs.append((folder, cpu, env))
        times = barrier.wave(["/bin/sh", "-c", 'exec "$CROSS_PRODUCT" -script "$CROSS_DRIVER"'], jobs, op, info["cpu"])
        for position, (role, observation) in enumerate(zip(order, times, strict=True), 1):
            folder = folders[role]
            tcl_ms = elapsed(folder, role, op, op)
            require(tcl_ms <= observation["release_to_exit_ms"] + .001, f"Tcl clock exceeds exit clock: {folder}")
            if role != "native":
                clean(folder / "design.db")
            if role == "duckdb" and op == "write":
                bench.write_receipt((folder / "write.log").read_text(errors="replace").splitlines(), "single", 1)
            rows.append(dict(fixture=fixture, block=block, sample="formal" if block else "warmup",
                             role=role, position=position, command=op, tcl_ms=tcl_ms, **observation))
    native = folders["native"] / "export.def"
    receipts = dict(native=dict(export=common.fingerprint(native, source["native_export_sha256"]),
                                bytes=native.stat().st_size, path=str(native)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {role: pool.submit(verify, info, source, role, folders[role], cpu, native)
                   for role, cpu in zip(ROLES[:2], cpus)}
        receipts.update({role: future.result() for role, future in futures.items()})
    if block == 0:
        dest = out / (fixture + "-native.def")
        shutil.copyfile(native, dest)
        common.fingerprint(dest, source["native_export_sha256"])
    for row in rows:
        item = receipts[row["role"]]
        row.update(file=item["path"], file_bytes=item["bytes"], export_sha256=item["export"]["sha256"])
    common.save(out / f"{fixture}-{block}-validation.json", receipts)
    return rows


def summarize(rows):
    formal = [row for row in rows if row["block"]]
    require(len(rows) == (BLOCKS + 1)*12 and len(formal) == BLOCKS*12, "Incomplete matrix")
    results = []
    for fixture in common.DESIGNS:
        for op in ("write", "read"):
            for role in ROLES:
                def series(target):
                    selected = sorted((row for row in formal if (row["fixture"], row["command"], row["role"])
                                       == (fixture, op, target)), key=lambda row: row["block"])
                    require([row["block"] for row in selected] == list(range(1, BLOCKS + 1)), "Missing block")
                    return selected
                selected = series(role)
                ratios = {other: [row["tcl_ms"]/peer["tcl_ms"] for row, peer in zip(selected, series(other))]
                          for other in ROLES if other != role}
                results.append(dict(fixture=fixture, command=op, role=role, n=BLOCKS,
                                    tcl_ms=median(row["tcl_ms"] for row in selected),
                                    release_to_exit_ms=median(row["release_to_exit_ms"] for row in selected),
                                    file_bytes=sorted({row["file_bytes"] for row in selected}),
                                    paired_tcl_over=ratios, median_paired_tcl_over={key: median(v) for key,v in ratios.items()}))
    return results


def run(info, out, raw, cpus, coord):
    manifest = out / "manifest.json"
    context = dict(**info, raw=str(raw), started=now(), warmups=1, formal_blocks=BLOCKS, setup_cpus=cpus,
                   coordinator=coord, locks=bench.LOCKS, read_mode="ordered", duckdb_write="ALL single 1 MiB",
                   clocks="primary: synchronous Tcl command; secondary: parent release through normal process exit")
    common.save(manifest, dict(**context, status="RUNNING"))
    try:
        drivers(raw)
        context["drivers_generated"] = [common.fingerprint(raw / name) for name in ("database.tcl", "native.tcl")]
        rows = []
        with (out / "samples.tsv").open("x") as stream:
            for block in range(BLOCKS + 1):
                fixtures = list(common.DESIGNS)
                if not block % 2:
                    fixtures.reverse()
                print(f"{now()} {'formal' if block else 'warmup'} block {block} start", flush=True)
                for fixture in fixtures:
                    chunk = measure(info, raw, out, block, fixture, cpus)
                    clock.record(stream, chunk)
                    rows.extend(chunk)
                    print(f"{now()} {fixture} block {block} validated", flush=True)
        summary = summarize(rows)
        common.save(out / "summary.json", summary)
        require(identity() == info, "Inputs, products or gates changed")
        context["files"] = {path.name: common.sha(path) for path in out.iterdir() if path != manifest}
        common.save(manifest, dict(**context, status="PASS", finished=now()))
        print(json.dumps([{k:v for k,v in row.items() if not k.startswith(("paired","median_paired"))} for row in summary]), flush=True)
    except BaseException as error:
        common.save(manifest, dict(**context, status="FAILED", error=repr(error), finished=now()))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--reserved", action="store_true", help="adopt the exact lock files on descriptors 7,8,9")
    args = parser.parse_args()
    with ExitStack() as stack:
        if args.go:
            for descriptor, name in enumerate(bench.LOCKS, 7):
                path = Path(f"/tmp/{name}.lock")
                handle = stack.enter_context(os.fdopen(descriptor, "rb") if args.reserved else path.open("rb"))
                require(os.path.samestat(os.fstat(handle.fileno()), path.stat()), "Wrong reservation descriptor")
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = identity()
        cpus, coord = barrier.allocate(info["cpu"], 3)
        if not args.go:
            print(json.dumps(dict(status="PREFLIGHT", products=info["products"], gate=info["gate"], cpus=cpus)))
            return
        os.sched_setaffinity(0, {coord})
        raw = Path(tempfile.mkdtemp(prefix="cross-engine-", dir="/tmp"))
        out = HERE / ("cross_engine_results_" + raw.name.removeprefix("cross-engine-"))
        out.mkdir()
        print(f"{now()} raw={raw} evidence={out}", flush=True)
        run(info, out, raw, cpus, coord)


if __name__ == "__main__":
    main()
