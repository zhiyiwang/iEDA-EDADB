"""Prepare independent iDB processes in parallel, then release writes serially on the reference CPU."""
import argparse
import csv
import fcntl
import json
import os
import select
import subprocess
from contextlib import ExitStack
from pathlib import Path

from write_cost import HERE, REFERENCE, bench
from core_nested.storage import Oracle, ident

ROUTES = {"rel16": ("iNetSD", "16"), "nest16": ("iNetSD,iPinSD", "16"),
          "rel1": ("iNetSD", "1"), "nest1": ("iNetSD,iPinSD", "1")}
ORDERS = [tuple(ROUTES)] + [tuple(tuple(ROUTES)[(index+offset)%4] for index in (0, 1, 3, 2))
                            for offset in range(4)]


def compare(oracle):
    schema = oracle.schema("ref")
    if schema != oracle.schema("actual"):
        raise ValueError("Column schema mismatch")
    parts = []
    for table in schema:
        left, right = ("SELECT * FROM " + alias + "." + ident(table) for alias in ("ref", "actual"))
        parts.extend(f"SELECT 1 WHERE EXISTS ({first} EXCEPT ALL {second})"
                     for first, second in ((left, right), (right, left)))
    if oracle.query(" UNION ALL ".join(parts)):
        raise ValueError("Reopened file differs from verified product data")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    ref = json.loads(REFERENCE.read_text())
    cpu = ref["cpu"]
    setup_cpus = sorted(os.sched_getaffinity(0) - {cpu})
    if Path("/tmp") not in out.parents or len(setup_cpus) < 8 or cpu not in os.sched_getaffinity(0):
        raise ValueError("Use the reference CPU, eight setup CPUs and a new temporary directory")
    out.mkdir()
    for item in (ref["binary"], ref["cli"], *ref["inputs"].values(), *ref["drivers"]):
        bench.fingerprint(Path(item["path"]), item["sha256"])
    probe = out / "threshold.so"
    subprocess.run(["g++", "-O2", "-std=c++17", "-shared", "-fPIC", "-I/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6",
                    HERE / "checkpoint_trial.cpp", "-o", probe, "-ldl"], check=True)
    driver = REFERENCE.parent / "completion.tcl"
    databases = []
    with ExitStack() as locks:
        for name in ("pin-batch", "net-window-pairs"):
            fcntl.flock(locks.enter_context(Path(f"/tmp/{name}.lock").open("a")), fcntl.LOCK_EX)
        stream = locks.enter_context((out / "samples.tsv").open("x"))
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["design", "pair", "role", "tcl_ms"])
        for pair, order in enumerate(ORDERS):
            with ExitStack() as stack:
                jobs = []
                for design, source in ref["inputs"].items():
                    for role in order:
                        folder = out / f"{design}-{pair}-{role}"
                        folder.mkdir()
                        db = folder / "design.db"
                        reader, notifier = os.pipe()
                        ready = stack.enter_context(os.fdopen(reader, "rb", buffering=0))
                        log = stack.enter_context((folder / "write.log").open("xb"))
                        selector, threshold = ROUTES[role]
                        env = dict(bench.environment(), PERF_MODE="write", EDADB_STAGE_TIMING="0",
                                   EDADB_DUCKDB_THREADS="1", EDADB_DUCKDB_NESTED_ROOT=selector,
                                   INPUT_DEF=source["path"], EDADB_DB_PATH=str(db), PAIRS_READY_FD=str(notifier),
                                   LD_PRELOAD=str(probe), PIN_CHECKPOINT_MIB=threshold)
                        with os.fdopen(notifier, "wb"):
                            proc = subprocess.Popen(["taskset", "-c", str(setup_cpus[len(jobs)]), ref["binary"]["path"],
                                    "-script", driver], env=env, cwd=folder, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.PIPE, pass_fds=(notifier,))
                        stack.callback(proc.wait)
                        stack.callback(proc.kill)
                        jobs.append((ready, proc, design, role, db))
                for ready, proc, design, role, db in jobs:
                    if not select.select([ready], [], [], 240)[0] or ready.read(1) != b"R":
                        raise ValueError(f"Process did not reach write gate: {db}")
                for ready, proc, design, role, db in jobs:
                    for thread in Path(f"/proc/{proc.pid}/task").iterdir():
                        os.sched_setaffinity(int(thread.name), {cpu})
                    proc.communicate(b"GO\n", timeout=120)
                    if proc.returncode or not db.stat().st_size or Path(str(db)+".wal").exists():
                        raise ValueError(db)
                    log_path = db.parent / "write.log"
                    setting = [line for line in log_path.read_text(errors="replace").splitlines()
                               if line.startswith("PIN_THRESHOLD")]
                    if setting != ["PIN_THRESHOLD\t" + ROUTES[role][1] + ".0 MiB"]:
                        raise ValueError(log_path)
                    elapsed, _ = bench.parse(log_path, "write", False)
                    writer.writerow([design, pair, role, elapsed])
                    layout = "net" if role.startswith("rel") else "net_pin"
                    baseline = Path(ref["raw_directory"]) / f"{design}-1-{layout}" / "design.db"
                    databases.append((baseline, db))
            stream.flush()
            print("Finished block", pair, flush=True)
    for baseline, db in databases:
        compare(Oracle(ref["cli"]["path"], cpu, ref=baseline, actual=db))
    bench.save(out / "audit.json", dict(checked_files=len(databases), product=ref["binary"],
               reference=bench.fingerprint(REFERENCE), samples=bench.fingerprint(out / "samples.tsv"),
               driver=bench.fingerprint(driver), probe=bench.fingerprint(HERE / "checkpoint_trial.cpp"),
               runner=bench.fingerprint(Path(__file__).resolve()), cpu=cpu, setup_cpus=setup_cpus[:8],
               schedule="1 warmup, 4 position/predecessor-balanced blocks; fresh process and file; serial Tcl time incl close; EXCEPT ALL both ways"))


if __name__ == "__main__":
    main()
