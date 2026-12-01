"""Diagnose the same two Pin layouts as the accepted V2 run, without changing the product."""
import argparse
import csv
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as bench
from storage_block.pairs import prewarm

REFERENCE = HERE / "results/formal/nested-inline-v2-formal-3way/manifest.json"


def sample(folder, source, binary, probe, cpu, role):
    folder.mkdir()
    db = folder / "design.db"
    env = dict(bench.environment(), EDADB_STAGE_TIMING="1", PERF_MODE="write",
               INPUT_DEF=source["path"], EDADB_DB_PATH=str(db), EDADB_DUCKDB_THREADS="1",
               EDADB_DUCKDB_NESTED_ROOT=role, LD_PRELOAD=str(probe))
    log = folder / "write.log"
    with log.open("x") as stream:
        subprocess.run(["taskset", "-c", str(cpu), binary, "-script", bench.TCL], cwd=folder,
                       env=env, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=240)
    wall, timers = bench.parse(log, "write", True)
    def elapsed(kind, key):
        return timers[kind, key][0] / 1e6
    init, create, data, other = (elapsed("STAGE", key) for key in ("init", "create", "write", "other"))
    pin, commit = (elapsed("DETAIL", key) for key in ("adapter.root.Pin", "adapter.transaction.commit"))
    schema_commit = elapsed("DETAIL", "schema.commit")
    groups = dict(init=init, ddl=create-schema_commit, schema_commit=schema_commit, pin=pin,
                  data_rest=data-pin-commit, design_commit=commit, other=other,
                  wrapper=wall-elapsed("STAGE", "command"))
    if min(groups.values()) < 0 or abs(sum(groups.values())-wall) > 0.002:
        raise ValueError(f"Nonexclusive timers: {log}")
    bounds, sync = {}, []
    for line in log.read_text(errors="replace").splitlines():
        fields = line.split("\t")
        if fields[0] == "COMMIT_BOUND":
            _, phase, entering, tid, when = fields
            bounds[phase, entering] = (int(tid), int(when))
        if fields[0] == "COMMIT_EVENT" and fields[1] in ("fsync", "fdatasync") and fields[-1] in (str(db), str(db)+".wal"):
            if fields[-2] != "0":
                raise ValueError(line)
            sync.append((int(fields[2]), int(fields[3]), int(fields[4])))
    if not db.stat().st_size or Path(str(db)+".wal").exists() or not sync:
        raise ValueError(f"Incomplete write or missing sync events: {log}")
    result = dict(tcl_ms=wall, **groups, db_bytes=db.stat().st_size)
    for label, phase in (("schema", "schema.commit"), ("design", "adapter.transaction.commit")):
        tid, start = bounds[phase, "1"]
        end_tid, end = bounds[phase, "0"]
        events = [(left, right) for thread, left, right in sync if start <= left <= right <= end and thread == tid]
        if end_tid != tid:
            raise ValueError(log)
        result[label+"_sync_ms"] = sum(right-left for left, right in events) / 1e6
        result[label+"_sync_calls"] = len(events)
    result["file_sync_calls"] = len(sync)
    result["file_sync_ms_all_threads"] = sum(right-left for _, left, right in sync) / 1e6
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    ref = json.loads(REFERENCE.read_text())
    cpu, binary = ref["cpu"], ref["binary"]
    if socket.gethostname() != ref["host"] or cpu not in os.sched_getaffinity(0):
        raise ValueError("Use the reference host and CPU")
    for item in (binary, *ref["inputs"].values(), *ref["drivers"]):
        bench.fingerprint(Path(item["path"]), item["sha256"])
    out = args.out.resolve()
    if Path("/tmp") not in out.parents:
        raise ValueError("Use a fresh directory under /tmp")
    out.mkdir()
    probe_src = HERE.parent / "pin_batch/commit_probe.cpp"
    probe = out / "commit.so"
    subprocess.run(["g++", "-O2", "-std=c++17", "-shared", "-fPIC", "-I/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6",
                    probe_src, "-o", probe, "-ldl"], check=True)
    bench.save(out / "manifest.json", dict(reference=bench.fingerprint(REFERENCE), binary=binary, cpu=cpu,
               probe=bench.fingerprint(probe_src), script=bench.fingerprint(Path(__file__).resolve()),
               inputs=ref["inputs"], method="Fresh process and DB. Tcl write only. Pair 0 is warmup."))
    with ExitStack() as stack:
        for name in ("pin-batch", "net-window-pairs"):
            lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stream = stack.enter_context((out / "samples.tsv").open("x"))
        writer = None
        for pair in range(5):
            for offset, (design, source) in enumerate(ref["inputs"].items()):
                roles = ("iNetSD", "iNetSD,iPinSD")
                for role in roles if (pair+offset)%2 == 0 else reversed(roles):
                    prewarm([Path(source["path"]), *(Path(item["path"]) for item in ref["drivers"]
                                                     if Path(item["path"]).suffix in {".lef", ".tlef"})])
                    row = dict(design=design, pair=pair, role=role, **sample(
                        out / f"{design}-{pair}-{role}", source, binary["path"], probe, cpu, role))
                    if writer is None:
                        writer = csv.DictWriter(stream, list(row), delimiter="\t", lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(row)
                    stream.flush()
                    print(design, pair, role, row["tcl_ms"], flush=True)


if __name__ == "__main__":
    main()
