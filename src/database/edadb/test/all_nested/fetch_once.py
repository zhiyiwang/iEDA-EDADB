"""Private scalar-read A/B. compile-tests and gate are untimed; only time --go releases a benchmark."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
from statistics import median
import subprocess
import sys
from types import SimpleNamespace

sys.dont_write_bytecode = True
import bench
import check
from fetch_once_build import BASE, BUILD_SHA, CONTROL, CORE, HEADERS, HERE, PATCH, frozen, require

common = bench.common
prior = HERE / "results/bench-timing-v1-b4/manifest.json"
fixtures = {"filler": (2604, "c8900474aeaae4e762ff8333b49081c0c806eeeadd3b9118d1f1dee2f20f9bec"),
            "routed_irt": (1460, "2c0e0af3babf1a5c29e587ab8ded84d55c19e12b74431392cea108687470a664")}


def identity(build):
    common.fingerprint(prior, "20b58f5a23cbc75dbe14d44177d9838106a8c292f1eee3c32f495cf44ea72d63")
    history = frozen.load(prior)
    require(history["status"] == "PASS" and history["host"] == socket.gethostname(), "wrong host/baseline")
    common.fingerprint(BASE / "iEDA", CONTROL)
    common.fingerprint(BASE / "build.json", BUILD_SHA)
    common.fingerprint(Path(history["gate"]["path"]), history["gate"]["sha256"])
    for item in [*history["inputs"].values(), *history["drivers"]]:
        common.fingerprint(Path(item["path"]), item["sha256"])
    candidate = frozen.load(build / "build.json")
    require(candidate["control"] == CONTROL and candidate["control_build"] == BUILD_SHA and
            candidate["binary"] != CONTROL and candidate["delta"].keys() == HEADERS and
            candidate["patch"] == common.sha(PATCH), "wrong build")
    for name, sha in candidate["delta"].items():
        common.fingerprint(build / "source" / name, sha)
    return dict(control=history["binary"], candidate=common.fingerprint(build / "iEDA", candidate["binary"]),
                graph=common.fingerprint(build / "graph", candidate["graph"]), build=common.fingerprint(build / "build.json"),
                patch=candidate["patch"], gate=history["gate"], inputs=history["inputs"],
                db={name: common.fingerprint(Path(history["raw"]) / (name + "-1-all-single-1/design.db"), sha)
                    for name, (_, sha) in fixtures.items()})


def compile_tests(build, out):
    compiler = "g++-10"
    core_test = frozen.CORE / "test/duckdb/DbDuckdbStatement.cpp"
    sources = [HERE / "fetch_once_test.cpp", core_test]
    result = dict(files=[common.fingerprint(path) for path in sources], commands=[], products={})
    for role, snap in (("control", BASE), ("candidate", build)):
        result[role] = {name: common.sha(snap / "source" / name) for name in HEADERS}
        for path in sources if role == "candidate" else sources[:1]:
            binary = out / (role + "-" + path.stem)
            argv = [compiler, "-std=c++17", "-O2", "-DNDEBUG", "-DEDADB_BACKEND_DUCKDB=1",
                    "-DEDADB_ENABLE_PROFILING=0", "-I" + str(snap / "source" / CORE / "include"),
                    "-I" + str(bench.DUCK), str(path), "-L" + str(bench.DUCK), "-Wl,-rpath," + str(bench.DUCK),
                    "-lduckdb", "-o", str(binary)]
            if path == sources[0]:
                argv.append("-Wl,--wrap=_ZNK6duckdb9DataChunk8GetValueEmm")
            with binary.with_suffix(".compile.log").open("xb") as log:
                subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, check=True)
            result["commands"].append(argv)
            result["products"][binary.name] = common.fingerprint(binary)
    common.save(out / "tests.json", result)


def copy_db(info, fixture, folder):
    folder.mkdir()
    item = info["db"][fixture]
    source = Path(item["path"])
    require(not Path(str(source) + ".wal").exists(), "source has WAL")
    db = folder / "design.db"
    shutil.copyfile(source, db)
    common.fingerprint(db, item["sha256"])
    return db


def gate(info, tests, out):
    checks = frozen.load(tests / "tests.json")
    delta = frozen.load(Path(info["build"]["path"]))["delta"]
    require(checks["candidate"] == delta and checks["control"] == {
        name: common.sha(BASE / "source" / name) for name in HEADERS}, "wrong tested headers")
    for item in checks["files"]:
        common.fingerprint(Path(item["path"]), item["sha256"])
    units = {}
    for name, item in checks["products"].items():
        binary = Path(item["path"])
        common.fingerprint(binary, item["sha256"])
        argv = [binary, name.split("-")[0]] if name.endswith("fetch_once_test") else [binary]
        log = out / (name + ".log")
        with log.open("xb") as stream:
            subprocess.run(argv, cwd=out, env=check.environment(), stdout=stream, stderr=subprocess.STDOUT, check=True)
        units[name] = common.fingerprint(log)
    require(len(units) == 3, "missing unit tests")
    ref = frozen.load(Path(info["gate"]["path"]))
    args = SimpleNamespace(binary=Path(info["candidate"]["path"]), graph=Path(info["graph"]["path"]),
                           lefs=[Path(check.pin.locked(item)["path"]) for item in ref["lefs"]])
    cases = {}
    for name, (count, sha) in fixtures.items():
        folder = out / name
        db = copy_db(info, name, folder)
        case = ref["cases"][name]
        source = Path(info["inputs"][name]["path"])
        record = {}
        for mode in ("ordered", "lookup"):
            check.product(args, folder, mode, "read", source, db, record, {"IEDA_EDADB_READ_MODE": mode})
            export = folder / (mode + ".def")
            record[mode]["def"] = common.fingerprint(export, case["native_sha256"])
            section, = re.findall(rb"^COMPONENTS\s+\d+\s*;\s*$(.*?)^END COMPONENTS$", export.read_bytes(), re.M | re.S)
            require(count == check.pin.def_count(export, "COMPONENTS") == len(re.findall(rb"^\s*- ", section, re.M)),
                    "wrong Instance output")
            record[mode].update(instances=count, component_body_sha256=hashlib.sha256(section).hexdigest())
        check.graph(args, folder, "graph", source, db, record, case["graph"]["oracle"])
        common.fingerprint(db, sha)
        require(not Path(str(db) + ".wal").exists(), "gate left WAL")
        cases[name] = record
    common.save(out / "gate.json", dict(status="PASS", identity=info, units=units, cases=cases,
                                        test_build=common.fingerprint(tests / "tests.json")))


def timing(info, approval, out, cpu, rounds):
    accepted = frozen.load(approval)
    require(accepted["status"] == "PASS" and accepted["identity"] == info
            and accepted["cases"].keys() == fixtures.keys(), "no matching candidate gate")
    require(cpu in os.sched_getaffinity(0), "timing CPU unavailable")
    staging, coord = bench.barrier.allocate(cpu, 2)
    os.sched_setaffinity(0, {coord})
    driver = out / "read.tcl"
    driver.write_text(bench.clock.completion_driver(common.TCL.read_text()))
    setup = [Path(item["path"]) for item in frozen.load(prior)["drivers"] if Path(item["path"]).suffix in (".lef", ".tlef")]
    context = dict(identity=info, gate=common.fingerprint(approval), rounds=rounds, cpu=cpu, staging=staging,
                   coordinator=coord, driver=common.fingerprint(driver), runner=common.fingerprint(Path(__file__)),
                   warmup_pairs_per_fixture=1)
    common.save(out / "manifest.json", dict(status="RUNNING", **context))
    pairs = {name: [] for name in fixtures}
    diagnostics = {}
    with (out / "samples.tsv").open("x") as stream, (out / "stages.tsv").open("x") as stages:
        for block in range(rounds + 2):
            diagnostic = block == rounds + 1
            for name in (list(fixtures) if block % 2 else reversed(fixtures)):
                roles = ["control", "candidate"]
                if (block % 2 == 0) != (name == "routed_irt"):
                    roles.reverse()
                jobs, dbs = [], []
                for role, setup_cpu in zip(roles, staging):
                    folder = out / f"{block}-{name}-{role}"
                    dbs.append(copy_db(info, name, folder))
                    env = bench.environment(folder, info["inputs"][name], "read")
                    if diagnostic:
                        env["EDADB_STAGE_TIMING"] = "1"
                    env.update(FETCH_BINARY=info[role]["path"], FETCH_DRIVER=str(driver))
                    jobs.append((folder, setup_cpu, env))
                bench.clock.prewarm(setup + dbs)
                wave = bench.barrier.wave(["sh", "-c", 'exec "$FETCH_BINARY" -script "$FETCH_DRIVER"'], jobs, "read", cpu)
                pair = {}
                for pos, (role, db, observed) in enumerate(zip(roles, dbs, wave), 1):
                    log = db.parent / "read.log"
                    elapsed, timers = common.parse(log, "read", diagnostic)
                    require(elapsed <= observed["release_to_exit_ms"] + .001, "inconsistent clocks")
                    require(not Path(str(db) + ".wal").exists(), "reader left WAL")
                    common.fingerprint(db, info["db"][name]["sha256"])
                    sample = "stage" if diagnostic else "formal" if block else "warmup"
                    pair[role] = dict(fixture=name, block=block, sample=sample, position=pos,
                                      role=role, tcl_ms=elapsed, log_sha256=common.sha(log), **observed)
                    if diagnostic:
                        duration, count = timers["DETAIL", "adapter.root.Instance"]
                        require(count == 1 and duration > 0, "missing Instance stage")
                        pair[role]["instance_ms"] = duration / 1e6
                bench.clock.record(stages if diagnostic else stream, list(pair.values()))
                if diagnostic:
                    baseline, candidate = (pair[role]["instance_ms"] for role in ("control", "candidate"))
                    diagnostics[name] = dict(control_ms=baseline, candidate_ms=candidate, ratio=candidate / baseline)
                elif block:
                    pairs[name].append(pair)
                print(f"{name} {sample} {block} complete", flush=True)
    summary = {}
    for name, data in pairs.items():
        summary[name] = {}
        for metric in ("tcl_ms", "release_to_exit_ms"):
            ratios = [pair["candidate"][metric] / pair["control"][metric] for pair in data]
            summary[name][metric] = dict(control=median(pair["control"][metric] for pair in data),
                                         candidate=median(pair["candidate"][metric] for pair in data),
                                         paired_ratios=ratios, paired_median=median(ratios),
                                         wins=sum(value < 1 for value in ratios))
    require(identity(Path(info["build"]["path"]).parent) == info, "inputs changed")
    common.save(out / "manifest.json", dict(status="PASS", **context, summary=summary, instance_diagnostic=diagnostics,
                                             stages=common.fingerprint(out / "stages.tsv"),
                                             samples=common.fingerprint(out / "samples.tsv")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("compile-tests", "gate", "time"))
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tests", type=Path)
    parser.add_argument("--gate", type=Path)
    parser.add_argument("--cpu", type=int, default=2)
    parser.add_argument("--rounds", type=int, choices=(4, 6, 8), default=4)
    parser.add_argument("--go", action="store_true", help="formal timing only, after explicit confirmation")
    args = parser.parse_args()
    if args.mode == "time" and not (args.go and args.gate) or args.mode == "gate" and not args.tests:
        parser.error("gate needs --tests; formal time needs --gate and --go")
    build = args.build.resolve()
    if args.mode == "compile-tests":
        compile_tests(build, frozen.fresh(args.out))
        return
    with ExitStack() as locks:
        for name in bench.LOCKS:
            lock = locks.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = identity(build)
        out = frozen.fresh(args.out)
        if args.mode == "gate":
            gate(info, args.tests, out)
        else:
            timing(info, args.gate, out, args.cpu, args.rounds)


if __name__ == "__main__":
    main()
