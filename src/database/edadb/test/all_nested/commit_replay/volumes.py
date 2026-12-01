"""Portable replay on Python 3.8; product runs use the original trace and timing driver."""
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time


CASES = ("filler", "routed_irt")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def device(directory):
    major_minor = subprocess.check_output(["findmnt", "-n", "-o", "MAJ:MIN", "-T", directory], text=True).strip()
    node = Path("/sys/dev/block", major_minor).resolve(strict=True)
    return node.parent if (node / "partition").exists() else node


def monitor(paths):
    nodes = {device(path) for path in paths}
    def snapshot():
        return {node.name: (node / "stat").read_text().split() for node in nodes}
    before = snapshot()
    start = time.monotonic()
    time.sleep(2)
    later = snapshot()
    duration = time.monotonic() - start
    return {name: {"seconds": round(duration, 3),
                   "write_MiB_s": round((int(after[6]) - int(before[name][6])) / 2048 / duration, 3),
                   "busy_pct": round((int(after[9]) - int(before[name][9])) / (10 * duration), 2)}
            for name, after in later.items()}


def replay(pack, case, target, manifest):
    data = memoryview((pack / (case + ".bin")).read_bytes())
    assert hashlib.sha256(data).hexdigest() == manifest["capture_payload_sha256"][case]
    calls = [line.split("\t")[1:] for line in (pack / (case + ".calls")).read_text().splitlines()]
    commit, = [row for row in calls if row[0] == "commit"]
    chunks, cursor = [], 0
    for op, phase, tid, flags, mode, offset, size, start, end, cpu in calls:
        if op == "commit":
            continue
        size = int(size)
        chunks.append((op, phase, int(offset), data[cursor:cursor + size]))
        cursor += size
    assert len(data) == cursor and sum(row[0] == "fsync" for row in chunks) == 3
    last_init = max(int(row[8]) for row in calls if row[1] == "init")
    pause = (int(commit[7]) - last_init) / 1e9
    assert pause >= 0
    fd = os.open(str(target), int(calls[0][3]) | os.O_CREAT | os.O_EXCL, int(calls[0][4]))
    syncs, events = [], []
    begin = None
    try:
        for op, phase, offset, chunk in chunks:
            if phase == "commit" and begin is None:
                time.sleep(pause)
                begin = time.monotonic_ns()
            start = time.monotonic_ns()
            if op == "fsync":
                os.fsync(fd)
            else:
                assert op == "pwrite"
                written = os.pwrite(fd, chunk, offset)
                assert written == len(chunk)
            end = time.monotonic_ns()
            events.append((op, phase, offset, len(chunk), start, end))
            if op == "fsync" and phase == "commit":
                syncs.append((end - start) / 1e6)
    finally:
        os.close(fd)
    assert len(syncs) == 2 and digest(target) == manifest["capture_db_sha256"][case]
    (target.parent / "events.json").write_text(json.dumps(events) + "\n")
    return {"first_sync_ms": syncs[0], "header_sync_ms": syncs[1], "sync_ms": sum(syncs),
            "replay_commit_ms": (end - begin) / 1e6}


def screen(pack, dirs, output, round_no):
    manifest = json.loads((pack / "manifest.json").read_text())
    results = []
    cases = CASES if round_no % 2 else CASES[::-1]
    for case in cases:
        order = list(enumerate(dirs))
        if (round_no + CASES.index(case)) % 2:
            order.reverse()
        for drive, path in order:
            job = path / ("screen-%d-%s" % (round_no, case))
            job.mkdir()
            row = dict(round=round_no, case=case, drive=drive, directory=str(path))
            row.update(replay(pack, case, job / "design.db", manifest))
            results.append(row)
    return results


def product(pack, dirs, output, round_no):
    base = pack / "src/database/edadb/test/all_nested"
    sys.path[:0] = [str(base / "commit_replay"), str(base / "product_windows"), str(base)]
    from run import bench_barrier, environment, equal_db, records, sql, stats
    cli = pack / "bin/duck-sql"
    cases = ("small",) if round_no == -1 else CASES[::1 if round_no % 2 else -1]
    cores, coordinator = bench_barrier.allocate(2, len(cases))
    jobs = []
    for case, cpu in zip(cases, cores):
        job = dirs[0] / ("product-%d-%s" % (round_no, case))
        job.mkdir()
        env = dict(environment(), DRIVER=str(pack / "driver.tcl"), APP=str(pack / "bin/iEDA"),
                   LD_PRELOAD=str(pack / "lib/trace.so") + ":" + str(pack / "lib/checkpoint.so"),
                   DESIGN_TCL_SCRIPT_DIR=str(pack / "script"), FOUNDRY_DIR=str(pack / "foundry"),
                   PERF_MODE="write", INPUT_DEF=str(pack / ("def/%s.def" % case)), EDADB_DB_PATH=str(job / "design.db"))
        jobs.append((job, cpu, env))
    bench_barrier.wave(["sh", "-c", 'exec "$APP" -script "$DRIVER"'], jobs, "command", 2)
    results = []
    for case, (job, cpu, env) in zip(cases, jobs):
        text = (job / "command.log").read_text()
        assert re.findall(r"^BENCH_TXN\t(.*)$", text, re.M) == ["BEGIN TRANSACTION;", "COMMIT;"]
        assert text.count("BENCH_CHECKPOINT\t1.0 MiB") == 1
        command, = re.findall(r"^EDADB_PERF\tedadb_write\t(\d+)$", text, re.M)
        ref = pack / ("ref/%s.db" % case)
        tables = sql(cli, ref, "SELECT table_name FROM duckdb_tables() WHERE NOT internal ORDER BY 1").splitlines()
        assert len(tables) == 15 and not (job / "design.db.wal").exists()
        equal_db(cli, ref, job / "design.db", tables)
        results.append(dict(round=round_no, case=case, save_ms=int(command)/1000, **stats(records(text), True)))
    return results


def main():
    mode, pack, output, *paths = sys.argv[1:]
    assert mode in ("screen", "product")
    pack, output = Path(pack).resolve(), Path(output).resolve()
    dirs = [Path(path).resolve(strict=True) for path in paths]
    output.mkdir()
    if mode == "screen":
        os.sched_setaffinity(0, {2})
    else:
        os.environ["LD_LIBRARY_PATH"] = str(pack / "lib")
        check = subprocess.check_output([pack / "bin/duck-sql", ":memory:", "SELECT version()"], text=True)
        assert check.strip() == "v1.5.6" and len(dirs) == 1
    meta = dict(host=platform.node(), kernel=platform.release(), python=sys.version, load=os.getloadavg(),
                mounts={str(path):subprocess.check_output(["findmnt", "-n", "-o", "SOURCE,FSTYPE", "-T", path],
                                                         text=True).strip() for path in dirs})
    (output / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    with (output / "samples.tsv").open("x") as sink, (output / "background.jsonl").open("x") as log:
        writer = None
        for round_no in range(-1 if mode == "product" else 0, 7):
            log.write(json.dumps(dict(round=round_no, load=os.getloadavg(), devices=monitor(dirs))) + "\n")
            log.flush()
            for row in (product if mode == "product" else screen)(pack, dirs, output, round_no):
                if writer is None:
                    writer = csv.DictWriter(sink, list(row), delimiter="\t", lineterminator="\n")
                    writer.writeheader()
                writer.writerow(row)
            sink.flush()
            print(mode, round_no, "verified", flush=True)


if __name__ == "__main__":
    main()
