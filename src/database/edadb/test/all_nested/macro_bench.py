"""Sky130 end-to-end: native DEF, SQLite PK/FK, same iEDA DuckDB relational and nested layouts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import csv
import filecmp
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

import macro_check
import phase_compare
from macro_check import cross
from bench import barrier, clock, common, environment, require, storage

ROLES = ("native", "sqlite", "rel", "all")
FORMAL = 4
DIAGNOSTIC = 3


def validate(info, fixture, role, folder, cpu, native):
    source = info["inputs"][fixture]
    if role == "sqlite":
        return cross.verify(info, source, role, folder, cpu, native)
    db = folder / "design.db"
    cross.clean(db)
    with (folder / "verify.log").open("xb") as log:
        subprocess.run(["taskset", "-c", str(cpu), info["products"]["duckdb"]["path"], "-script", common.TCL],
                       cwd=folder, env=environment(folder, source, "read"), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=600)
    cross.elapsed(folder, "duckdb", "read", "verify")
    cross.clean(db)
    export = common.fingerprint(folder / "export.def", source["native_export_sha256"])
    require(filecmp.cmp(folder / "export.def", native, shallow=False), "native export mismatch")
    oracle = storage.Oracle(info["sql_cli"]["path"], cpu, stored=db)
    schema = oracle.schema("stored")
    counts = {name: int(value) for name, value in oracle.counts("stored", schema).items()}
    return dict(export=export, layout=cross.bench.layout_receipt(schema, role), counts=counts, bytes=db.stat().st_size)


def measure(info, raw, block, fixture, cpus, gate):
    source = info["inputs"][fixture]
    diag = block > FORMAL
    sample = "diagnostic" if diag else "formal" if block else "warmup"
    roles = list(ROLES if fixture == "filler" else reversed(ROLES))
    offset = (block - 1) % len(roles)
    order = roles[offset:] + roles[:offset]
    folders = {role: raw / f"{block}-{fixture}-{role}" for role in order}
    for folder in folders.values():
        folder.mkdir(mode=0o700)
        cross.clean(folder / "design.db", fresh=True)
    rows = []
    for op in ("write", "read"):
        lefs = [Path(item["path"]) for item in info["drivers"] if Path(item["path"]).suffix in (".lef", ".tlef")]
        dbs = [folders[role] / "design.db" for role in roles if role != "native"]
        clock.prewarm([Path(source["path"]), *lefs, *(dbs if op == "read" else [])])
        jobs = []
        for role, setup in zip(order, cpus, strict=True):
            folder = folders[role]
            backend = "duckdb" if role in ("rel", "all") else role
            if backend == "duckdb" and op == "write":
                env = environment(folder, source, op, role, "single", 1, info["probe"]["path"])
            else:
                env = environment(folder, source, "read")
            env.update(PERF_MODE=op, EDADB_STAGE_TIMING="1" if diag and role != "native" else "0",
                       PRODUCT=info["products"][backend]["path"],
                       DRIVER=str(raw / ("native.tcl" if backend == "native" else "database.tcl")))
            jobs.append((folder, setup, env))
        times = barrier.wave(["sh", "-c", 'exec "$PRODUCT" -script "$DRIVER"'], jobs, op, info["cpu"])
        for pos, (role, obs) in enumerate(zip(order, times, strict=True), 1):
            backend = "duckdb" if role in ("rel", "all") else role
            folder = folders[role]
            log = folder / (op + ".log")
            if backend == "duckdb" and op == "write":
                cross.bench.write_receipt(log.read_text().splitlines(), "single", 1)
            phases = {}
            if diag:
                phases = phase_compare.timer_row(folder, backend, op, obs["release_to_exit_ms"])
                if backend == "duckdb":
                    require(log.read_text().splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") == 1,
                            "DuckDB session did not confirm one thread")
                elapsed = phases["command_ms"]
            else:
                elapsed = cross.elapsed(folder, backend, op, op)
            require(0 < elapsed <= obs["release_to_exit_ms"] + .001, "wrong timer boundaries")
            rows.append(dict(fixture=fixture, role=role, block=block, sample=sample, command=op,
                             position=pos, command_ms=elapsed, data_ms=phases.get("data_ex_commit_ms"),
                             init_ms=phases.get("init_ms"), ddl_ms=phases.get("create_ex_commit_ms"),
                             ddl_commit_ms=phases.get("schema_commit_ms"), data_commit_ms=phases.get("data_commit_ms"),
                             other_ms=phases.get("remainder_ms"), log_sha256=common.sha(log), **obs))
    native = folders["native"] / "export.def"
    native_digest = common.fingerprint(native, source["native_export_sha256"])
    with ThreadPoolExecutor(3) as pool:
        futures = {role: pool.submit(validate, info, fixture, role, folders[role], setup, native)
                   for role, setup in zip(ROLES[1:], cpus)}
        checks = {role: future.result() for role, future in futures.items()}
    checks["native"] = dict(export=native_digest, bytes=native.stat().st_size)
    require(checks["all"]["counts"] == gate["fixtures"][fixture] ==
            {name: checks["rel"]["counts"][name] for name in macro_check.check.ROOTS}, "root counts differ")
    for row in rows:
        row["file_bytes"] = checks[row["role"]]["bytes"]
    return rows, checks


def run(root, resume=False):
    info = macro_check.identity()
    gate_path = root / "coverage/gate.json"
    gate = json.loads(gate_path.read_bytes())
    require(gate["status"] == "PASS" and gate["products"] == info["products"], "wrong coverage gate")
    out = root / "timing"
    raw = Path(tempfile.mkdtemp(prefix="sky130-macro-"))
    cpus, coord = barrier.allocate(info["cpu"], len(ROLES))
    with ExitStack() as stack:
        macro_check.lock(stack)
        out.mkdir(exist_ok=resume)
        os.sched_setaffinity(0, {coord})
        cross.drivers(raw)
        context = dict(products=info["products"], graph=info["candidate_graph"], candidate_build=info["candidate_build"],
                       inputs=info["inputs"], lefs_and_drivers=info["drivers"], probe=info["probe"],
                       gate=common.fingerprint(gate_path), raw=str(raw), started=cross.now(), host=info["host"],
                       runner=common.fingerprint(Path(__file__)), live_trailing_newline_only=info["live_trailing_newline_only"],
                       helpers=[common.fingerprint(Path(mod.__file__)) for mod in (macro_check, cross, phase_compare, barrier, clock)],
                       timing_cpu=info["cpu"], setup_cpus=cpus, warmup=1, formal=FORMAL, diagnostic=DIAGNOSTIC)
        manifest = out / "manifest.json"
        rows = []
        if resume:
            old = json.loads(manifest.read_text())
            require(old["status"] == "FAIL" and "adapter.transaction.begin" in old["error"] and
                    all(old[key] == context[key] for key in ("products", "inputs", "probe", "gate", "formal",
                        "diagnostic", "timing_cpu", "setup_cpus")), "not the interrupted diagnostic batch")
            with (out / "samples.tsv").open() as stream:
                rows = list(csv.DictReader(stream, delimiter="\t"))
            expected = {(block, fixture, role, op) for block in range(FORMAL + 1)
                        for fixture in common.DESIGNS for role in ROLES for op in ("read", "write")}
            seen = set()
            for row in rows:
                block = row["block"] = int(row["block"])
                row["command_ms"] = float(row["command_ms"])
                fixture, role, op = row["fixture"], row["role"], row["command"]
                key = block, fixture, role, op
                require(key in expected - seen and row["sample"] == ("formal" if block else "warmup"),
                        "unexpected retained sample")
                seen.add(key)
                log = Path(old["raw"])/f"{block}-{fixture}-{role}"/(op+".log")
                common.fingerprint(log, row["log_sha256"])
                receipt = json.loads((out / f"verify-{block}-{fixture}.json").read_text())[role]
                require(receipt["export"]["sha256"] == info["inputs"][fixture]["native_export_sha256"] and
                        cross.elapsed(log.parent, "duckdb" if role in ("all", "rel") else role, op, op) ==
                        row["command_ms"], "unverified retained sample")
            require(seen == expected and not (out/"interrupted.json").exists(), "incomplete formal evidence")
            common.save(out / "interrupted.json", old)
            context.update(raw=old["raw"], diagnostic_raw=str(raw), started=old["started"],
                           retained_formal=common.fingerprint(out/"samples.tsv"), diagnostic_restart=cross.now())
        common.save(manifest, dict(**context, status="RUNNING"))
        try:
            with (out / "samples.tsv").open("a" if resume else "x") as stream:
                for block in range(FORMAL + 1 if resume else 0, 1 + FORMAL + DIAGNOSTIC):
                    for fixture in (common.DESIGNS if block % 2 else reversed(common.DESIGNS)):
                        chunk, checks = measure(info, raw, block, fixture, cpus, gate)
                        clock.record(stream, chunk)
                        rows.extend(chunk)
                        common.save(out / f"verify-{block}-{fixture}.json", checks)
                        print(f"{cross.now()} {fixture} block {block} verified", flush=True)
            summary = []
            for fixture in common.DESIGNS:
                for role in ROLES:
                    for op in ("read", "write"):
                        group = [row for row in rows if (row["fixture"], row["role"], row["command"]) == (fixture, role, op)]
                        formal = [row["command_ms"] for row in group if row["sample"] == "formal"]
                        diag = [row["data_ms"] for row in group if row["sample"] == "diagnostic"]
                        require(len(formal) == FORMAL and len(diag) == DIAGNOSTIC, "missing samples")
                        summary.append(dict(fixture=fixture, role=role, command=op, full_ms=median(formal),
                                            data_ms=median(diag) if role != "native" else None))
            common.save(out / "summary.json", summary)
            require(macro_check.identity()["products"] == info["products"], "products changed")
            common.save(manifest, dict(**context, status="PASS", ended=cross.now(),
                        hashes={file.name: common.sha(file) for file in out.iterdir() if file != manifest}))
        except BaseException as error:
            common.save(manifest, dict(**context, status="FAIL", error=repr(error)))
            raise


if __name__ == "__main__":
    require(len(sys.argv) == 2 or sys.argv[2:] == ["--resume-diagnostics"], "unexpected arguments")
    run(Path(sys.argv[1]).resolve(), len(sys.argv) == 3)
