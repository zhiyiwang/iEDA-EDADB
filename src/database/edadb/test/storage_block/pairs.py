"""Paired pin_batch Tcl commands and, independently, command entry to normal process exit.

See pairs.md for boundaries, gates and examples. No product is started by --help.
"""
import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import select
import shutil
import socket
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as bench

REFERENCE = HERE.parent / "pin_batch/results/formal/manifest.json"
PIN = Path("/tmp/pin-batch-duck-v1/iEDA")
CANDIDATE = Path("/tmp/start-one-duck-final/iEDA")
GATE = Path("/tmp/start-one-check-final/manifest.json")
RETIRED = {"4e037a3ac1a664d1df9441de6ee8d3075c98005ca08be2dee9aa790fc2641000",
           "1ffc21f1a88d432eea7ed3734f329c504d85b43e49a5daad275a0ae7f02015e0"}
BLOCK = "EDADB_DUCKDB_BLOCK_SIZE"
THREADS = "EDADB_DUCKDB_THREADS"
DEFAULT_BYTES = 262144
ROLES = ("control", "candidate")
LANES = ("command", "completion")
SIZES = (32768, 65536, 131072, 262144)


def load(path):
    return json.loads(path.read_text())


def settings(size, startup_one=False):
    env = {} if size is None else {BLOCK: str(size)}
    if startup_one:
        env[THREADS] = "1"
    return env


def identity(args):
    ref = load(REFERENCE)
    pin = ref["binaries"]["candidate"]
    if (ref["status"] != "PASS" or ref["mode"] != "timing" or set(ref["inputs"]) != set(bench.DESIGNS)
            or pin["path"] != str(PIN) or socket.gethostname() != ref["host"]):
        raise ValueError("Unexpected pin_batch reference or host")
    sources = {}
    for name, item in ref["inputs"].items():
        path = bench.WORK / "result" / bench.DESIGNS[name]
        if str(path) != item["path"]:
            raise ValueError(f"Unexpected input: {item}")
        sources[name] = dict(bench.fingerprint(path, item["sha256"]), bytes=path.stat().st_size,
                             native_export_sha256=item["native_export_sha256"])
    deps = [bench.fingerprint(Path(row["path"]), row["sha256"]) for row in ref["drivers_and_lefs"]]
    if str(bench.TCL) not in {row["path"] for row in deps}:
        raise ValueError("Product Tcl not covered by pin_batch fingerprints")
    baseline = bench.fingerprint(PIN, pin["sha256"])
    roles = {}
    for role, path, size in zip(ROLES, (args.candidate if args.same_binary else PIN, args.candidate),
                                (args.a_block_size, args.b_block_size)):
        path = path.resolve(strict=True)
        build_path = path.parent / "build.json"
        build = load(build_path)
        binary = bench.fingerprint(path, build["binary_sha256"])
        if (not os.access(path, os.X_OK) or binary["sha256"] in RETIRED or build["engine"] != "duckdb" or
                (binary["sha256"] != baseline["sha256"] and build["reference_sha256"] != baseline["sha256"])):
            raise ValueError(f"Expected a product derived from the pin_batch baseline: {path}")
        roles[role] = dict(binary=binary, build=bench.fingerprint(build_path),
                           env=settings(size, role == "candidate" and args.b_startup_one),
                           expected_block_bytes=size or DEFAULT_BYTES)
    if roles["control"] == roles["candidate"]:
        raise ValueError("Identical A/B treatments")
    cli = ref["duck_sql"]
    return dict(cpu=ref["cpu"], host=ref["host"], threads=1, read_mode="ordered", nested_root="iNetSD",
                reference=bench.fingerprint(REFERENCE), pin=baseline, inputs=sources, roles=roles,
                cli=bench.fingerprint(Path(cli["path"]), cli["sha256"]), drivers_and_lefs=deps,
                runner=bench.fingerprint(Path(__file__).resolve()), warmup_pairs=1, formal_pairs=6,
                cache="full sequential pre-read of LEFs and source DEF; also own DB on every restore",
                denominator="speedup=A_ms/B_ms; time reduction=(A_ms-B_ms)/A_ms; warmups excluded")


def check_gate(args, info):
    roles = info["roles"]
    candidate = roles["candidate"]
    if args.gate.exists():
        gate = load(args.gate)
        if (gate.get("phase"), gate.get("status")) != ("check", "PASS"):
            raise ValueError(f"Gate is not PASS: {args.gate}; do not start")
        if (gate.get("candidate_sha256") != candidate["binary"]["sha256"]
                or gate.get("candidate_build") != candidate["build"]
                or gate.get("block_size") != candidate["expected_block_bytes"]
                or gate.get("candidate_env", {}) != candidate["env"]):
            raise ValueError(f"Gate does not cover this B binary, environment and block size: {args.gate}")
        for name, source in info["inputs"].items():
            case = gate["cases"][name]
            if (case["status"] != "PASS" or case["source"]["sha256"] != source["sha256"]
                    or case["native_def"]["sha256"] != source["native_export_sha256"]):
                raise ValueError(f"Gate does not cover {name} and its native DEF")
        if (gate.get("control_sha256") != roles["control"]["binary"]["sha256"]
                or gate.get("control_env", {}) != roles["control"]["env"]
                or roles["control"]["expected_block_bytes"] != gate["default_block_size"]):
            raise ValueError("Different A treatment: obtain matching acceptance")
        return dict(gate=bench.fingerprint(args.gate))
    raise ValueError(f"Missing product gate: {args.gate}")


def completion_driver(original):
    gate = ('    set ready [open /dev/fd/$::env(PAIRS_READY_FD) w]\n'
            '    puts -nonewline $ready R\n    close $ready\n'
            '    if {[gets stdin] ne "GO"} {error "missing parent release"}\n')
    for command in bench.COMMANDS:
        marker = f"    time_command edadb_{command} "
        if original.count(marker) != 1:
            raise ValueError(f"Review changed Tcl call: {marker}")
        original = original.replace(marker, gate + marker)
    export = "    def_save -path $::env(OUTPUT_DEF)\n"
    if original.count(export) != 1:
        raise ValueError("Review changed untimed DEF verification step")
    return original.replace(export, "")


def prewarm(paths):
    for path in paths:
        with path.open("rb") as stream:
            while stream.read(1024 * 1024):
                pass


def execute(binary, driver, folder, label, env, cpu, gated):
    argv = ["taskset", "-c", str(cpu), binary, "-script", driver]
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb", buffering=0) as ready, os.fdopen(write_fd, "wb") as notify, (
            folder / (label + ".log")).open("xb") as log:
        launch = time.monotonic_ns()
        with subprocess.Popen(argv, cwd=folder, env=dict(env, PAIRS_READY_FD=str(write_fd)) if gated else env,
                              stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                              pass_fds=(write_fd,) if gated else ()) as proc:
            notify.close()
            try:
                with os.fdopen(os.pidfd_open(proc.pid), "rb") as pidfd:
                    if gated:
                        readable = select.select([ready, pidfd], [], [], 600)[0]
                        if ready not in readable or ready.read(1) != b"R":
                            raise RuntimeError(f"Child failed before command entry: {log.name}")
                        release = time.monotonic_ns()
                        proc.stdin.write(b"GO\n")
                        proc.stdin.flush()
                    if not select.select([pidfd], [], [], 600)[0]:
                        raise TimeoutError(log.name)
                    exit_observed = time.monotonic_ns()
                    _, status, usage = os.wait4(proc.pid, 0)
                    proc.returncode = os.waitstatus_to_exitcode(status)
                    if proc.returncode:
                        raise subprocess.CalledProcessError(proc.returncode, argv)
            except BaseException:
                proc.kill()
                proc.wait()
                raise
    elapsed, _ = bench.parse(Path(log.name), env["PERF_MODE"], False)
    full_ms = (exit_observed - release) / 1e6 if gated else None
    if gated and full_ms + 0.001 < elapsed:
        raise ValueError(f"Command exceeds independently clocked completion window: {log.name}")
    return dict(tcl_ms=elapsed, launch_ns=launch, release_ns=release if gated else None, exit_ns=exit_observed,
                launch_to_exit_ms=(exit_observed - launch) / 1e6, release_to_exit_ms=full_ms,
                peak_rss_kib=usage.ru_maxrss)


def layout(db, info):
    literal = str(db).replace("'", "''")
    sql = (f"SET threads=1; ATTACH '{literal}' AS stored (READ_ONLY); "
           "SELECT to_json([block_size,total_blocks,used_blocks,free_blocks]) "
           "FROM pragma_database_size() WHERE database_name='stored'")
    block, total, used, free = json.loads(subprocess.check_output(
        ["taskset", "-c", str(info["cpu"]), info["cli"]["path"], ":memory:", sql],
        env=bench.environment(), text=True, timeout=60))
    if not total >= used > 0 or free != total - used:
        raise ValueError(f"Inconsistent on-disk allocation in {db}: {(total, used, free)}")
    return dict(block_bytes=block, total_blocks=total, used_blocks=used, free_blocks=free,
                db_bytes=db.stat().st_size)


def run_product(info, role, source, folder, db, command, driver, label, gated):
    target = info["roles"][role]
    export = folder / (label + ".def")
    env = dict(bench.environment(), **target["env"], PERF_MODE=command, INPUT_DEF=source["path"],
               EDADB_DB_PATH=str(db), OUTPUT_DEF=str(export), EDADB_STAGE_TIMING="0")
    paths = [Path(row["path"]) for row in info["drivers_and_lefs"] if Path(row["path"]).suffix in (".lef", ".tlef")]
    paths.append(Path(source["path"]))
    if command == "write":
        if db.exists():
            raise FileExistsError(db)
        env["EDADB_DUCKDB_NESTED_ROOT"] = "iNetSD"
    else:
        paths.append(db)
    prewarm(paths)
    result = execute(target["binary"]["path"], driver, folder, label, env, info["cpu"], gated)
    if not db.stat().st_size or db.with_suffix(db.suffix + ".wal").exists():
        raise ValueError(f"Missing standalone, cleanly closed database: {db}")
    if command == "read" and not gated:
        bench.fingerprint(export, source["native_export_sha256"])
    return result


def run_route(out, info, design, pair, position, role, complete_tcl):
    source = info["inputs"][design]
    folder = out / f"{design}-{pair}-{role}"
    folder.mkdir()
    db = folder / "design.db"
    measurements = {command: run_product(info, role, source, folder, db, command, complete_tcl, command, True)
                    for command in bench.COMMANDS}
    run_product(info, role, source, folder, db, "read", bench.TCL, "verify", False)
    actual = layout(db, info)
    if actual["block_bytes"] != info["roles"][role]["expected_block_bytes"]:
        raise ValueError(f"Unexpected on-disk block size: {db}: {actual}")
    rows = []
    for lane in LANES:
        gated = lane == "completion"
        for command, measurement in measurements.items():
            rows.append(dict(design=design, pair=pair, sample="formal" if pair else "warmup",
                             position=position, route=role, lane=lane, command=command,
                             ms=measurement["release_to_exit_ms" if gated else "tcl_ms"], **measurement,
                             def_input_bytes=source["bytes"], file=str(db), **actual,
                             verified_native_sha256=source["native_export_sha256"]))
    return rows


def record(stream, rows):
    writer = csv.DictWriter(stream, list(rows[0]), delimiter="\t", lineterminator="\n")
    if stream.tell() == 0:
        writer.writeheader()
    writer.writerows(rows)
    stream.flush()


def paired_rows(rows):
    metrics = {(row["lane"], row["command"], row["route"]): row["ms"] for row in rows}
    result = []
    for lane in LANES:
        for command in (*bench.COMMANDS, "write+read"):
            commands = bench.COMMANDS if command == "write+read" else (command,)
            before, after = (sum(metrics[lane, cmd, role] for cmd in commands) for role in ROLES)
            result.append(dict(design=rows[0]["design"], pair=rows[0]["pair"], sample=rows[0]["sample"],
                               order="/".join(dict.fromkeys(row["route"] for row in rows)),
                               lane=lane, command=command, A_ms=before, B_ms=after,
                               A_over_B=before / after, B_over_A=after / before,
                               reduced_fraction_of_A=(before - after) / before))
    return result


def measure(out, info):
    complete_tcl = out / "completion.tcl"
    complete_tcl.write_text(completion_driver(bench.TCL.read_text()))
    formal = {}
    with (out / "samples.tsv").open("x", newline="") as samples, (out / "pairs.tsv").open("x", newline="") as pairs:
        for design in info["inputs"]:
            for pair in range(7):
                rows = []
                for pos, role in enumerate(bench.order(pair, design), 1):
                    group = run_route(out, info, design, pair, pos, role, complete_tcl)
                    record(samples, group)
                    rows.extend(group)
                values = paired_rows(rows)
                record(pairs, values)
                if pair:
                    for row in values:
                        formal.setdefault((design, row["lane"], row["command"]), []).append(row)
                print(f"{design} pair {pair}: both files and native DEF verified", flush=True)
    summary = []
    for (design, lane, command), rows in formal.items():
        summary.append(dict(design=design, lane=lane, command=command, n=len(rows),
                            **{f"median_{key}": statistics.median(row[key] for row in rows)
                               for key in ("A_ms", "B_ms", "A_over_B", "B_over_A", "reduced_fraction_of_A")}))
    bench.save(out / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new raw batch directory under /tmp")
    parser.add_argument("--candidate", type=Path, default=CANDIDATE)
    parser.add_argument("--same-binary", action="store_true", help="use candidate for A as well as B")
    parser.add_argument("--a-block-size", type=int, choices=SIZES, help="A backend environment (default: unset)")
    parser.add_argument("--b-block-size", type=int, choices=SIZES, help="B backend environment (default: unset)")
    parser.add_argument("--b-startup-one", action=argparse.BooleanOptionalAction, default=True,
                        help="B-only EDADB_DUCKDB_THREADS=1 at open (default: enabled)")
    parser.add_argument("--gate", type=Path, default=GATE)
    parser.add_argument("--publish", action="store_true", help="copy compact PASS evidence into results/formal/<batch>")
    args = parser.parse_args()
    out = args.out.resolve()
    archive = HERE / "results/formal" / out.name
    if Path("/tmp") not in out.parents or out.exists() or (args.publish and archive.exists()):
        parser.error("Use fresh output paths")
    with Path("/tmp/pin-batch.lock").open("a") as lock, Path("/tmp/net-window-pairs.lock").open("a") as net_lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(net_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = identity(args)
        approval = check_gate(args, info)
        os.sched_setaffinity(0, {info["cpu"]})
        out.mkdir()
        manifest = out / "manifest.json"
        context = dict(**info, **approval, raw_directory=str(out))
        bench.save(manifest, dict(status="RUNNING", **context))
        try:
            measure(out, info)
            if identity(args) != info or check_gate(args, info) != approval:
                raise ValueError("Fingerprints or acceptance changed during the run")
            files = ("completion.tcl", "samples.tsv", "pairs.tsv", "summary.json")
            hashes = {name: bench.sha(out / name) for name in files}
        except BaseException as error:
            bench.save(manifest, dict(status="FAILED", error=str(error), **context))
            raise
        bench.save(manifest, dict(status="PASS", hashes=hashes, **context))
        if args.publish:
            archive.mkdir(parents=True)
            for name in (*files, "manifest.json"):
                shutil.copyfile(out / name, archive / name)


if __name__ == "__main__":
    main()
