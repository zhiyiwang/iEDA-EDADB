"""Reduce strace -ff -ttt -T -yy to exclusive stage/file totals; retain the complete traces."""
from collections import Counter
import csv
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from io_run import HERE, common

STAGES = ("init", "schema.commit", "adapter.transaction.commit", "close.Connection", "close.DuckDB", "post-command")
WRITES = ("write", "writev", "pwrite64", "pwritev", "pwritev2")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def table(path, rows):
    with path.open("x") as stream:
        writer = csv.DictWriter(stream, rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def micros(value):
    seconds, fraction = value.split(".")
    return int(seconds)*1_000_000 + int(fraction.ljust(6, "0"))


def reduce_sample(run, out, design, item):
    base = run / design
    db = item["db"]
    traces = sorted(base.glob("sys.*"))
    entries, edges, raw = [], [], []
    exits, perf, other_sync = [], [], []
    for trace in traces:
        tid = int(trace.suffix[1:])
        lines = trace.read_text().splitlines()
        raw.extend([f"== TID {tid} ==", *lines])
        for line in lines:
            if " exit_group(0)" in line:
                exits.append((tid, micros(line.split()[0])))
            if not re.search(r"^\d+\.\d+ \w+\(", line):
                check(not any(word in line for word in ("unfinished", "resumed", db)), line)
                continue
            time, call = line.split(" ", 1)
            start = micros(time)
            op = call.split("(", 1)[0]
            if re.match(r'write\(1<[^>]+>, "EDADB_PERF\\tedadb_write\\t', call):
                perf.append(start)
            mark = re.match(r'write\(2<[^>]+>, "IO_EDGE ([\w.]+) ([01])\\n", (\d+)\) = (\d+)', call)
            if mark:
                name, entering, requested, returned = mark.groups()
                check(requested == returned, line)
                edges.append((start, name, int(entering), tid))
                continue
            if op in ("io_submit","io_uring_enter","msync","syncfs","sync_file_range"):
                raise ValueError(f"Additional I/O mechanism needs attribution: {line}")
            if db not in call or not (call.startswith(('unlink(', 'unlinkat(', 'rename')) or
                                     re.search(r'<'+re.escape(db)+r'(?:[.>]| \(deleted\))', call)):
                if op in ("fsync","fdatasync"):
                    other_sync.append(line)
                continue
            if op in ("unlink", "unlinkat", "rename", "renameat", "renameat2"):
                rawpath = re.search(r'"('+re.escape(db)+r'[^"]*)"', call)[1]
                descriptor = "-"
            else:
                match = re.match(r'\w+\((\d+)<([^>]+)>', call)
                check(match, line)
                descriptor, rawpath = match.groups()
            target = rawpath.removesuffix(" (deleted)")
            check(target in (db, db+".wal"), f"unclassified database file: {line}")
            tail = re.search(r'\)\s+= (-?\d+) <([\d.]+)>$', line)
            check(tail and int(tail[1]) >= 0, line)
            returned, elapsed = int(tail[1]), micros(tail[2])
            requested, offset = 0, "-"
            if op in ("write", "pwrite64"):
                args = re.search(r', (\d+)'+(r', (\d+)' if op == "pwrite64" else '')+r'\)\s+=', call)
                check(args, line)
                requested = int(args[1])
                if op == "pwrite64":
                    offset = args[2]
            elif op in ("writev", "pwritev", "pwritev2"):
                lengths = re.findall(r'iov_len=(\d+)', call)
                count = re.search(r'\], (\d+)', call)
                check(count and len(lengths) == int(count[1]), "truncated iov: "+line)
                requested = sum(map(int, lengths))
            else:
                check(op in ("fsync","fdatasync","close","unlink","unlinkat","fallocate","ftruncate"), line)
            entries.append(dict(design=design, start_us=start, duration_us=elapsed, tid=tid, fd=descriptor,
                                file="wal" if target.endswith(".wal") else "main", call=op,
                                requested=requested, returned=returned, offset=offset))

    (out / f"{design}.strace.gz").write_bytes(gzip.compress(("\n".join(raw)+"\n").encode(), mtime=0))
    edges.sort()
    owners = {edge[3] for edge in edges}
    check(len(owners) == 1 and len(exits) == 1 and exits[0][0] in owners and exits[0][1] > edges[-1][0],
          "missing final exit or concurrent marker owners")
    stack, windows = [], []
    for stamp, name, entering, tid in edges:
        if entering:
            stack.append((stamp, name))
        else:
            begin, active = stack.pop()
            check(active == name, "unbalanced markers")
            windows.append((begin, stamp, name))
    check(not stack, "incomplete markers")
    for required in ("command","schema.commit","adapter.transaction.commit","close.DuckDB"):
        check(sum(name == required for _,_,name in windows) == 1, required)
    command_end, = [end for _,end,name in windows if name == "command"]
    check(len(perf) == 1 and command_end < perf[0], "missing Tcl timing-end evidence")
    for required in ("close.Connection","close.DuckDB"):
        check(any(begin > perf[0] and name == required for begin,_,name in windows), "missing final "+required)
    edges_out = [dict(design=design, time_us=stamp, name=name, enter=entering, tid=tid)
                 for stamp,name,entering,tid in edges]
    entries.sort(key=lambda row: row["start_us"])
    for row in entries:
        start, finish = row["start_us"], row["start_us"] + row["duration_us"]
        check(not any(start < stamp < finish for stamp,_,_,_ in edges), "syscall crosses stage boundary")
        check(not start < perf[0] < finish, "syscall crosses Tcl completion marker")
        inside = [name for begin,end,name in windows if begin <= start and finish <= end]
        row["stage"] = inside[0] if inside else ("post-command" if start >= command_end else "outside")
    totals = []
    for stage in dict.fromkeys([*STAGES, *(row["stage"] for row in entries)]):
        for target in ("main","wal"):
            group = [row for row in entries if (row["stage"],row["file"]) == (stage,target)]
            writes = [row for row in group if row["call"] in WRITES]
            counts = Counter(row["call"] for row in group)
            totals.append(dict(design=design, stage=stage, file=target, writes=len(writes),
                requested=sum(row["requested"] for row in writes), returned=sum(row["returned"] for row in writes),
                fsync=counts["fsync"], fdatasync=counts["fdatasync"], close=counts["close"],
                sync_us=sum(row["duration_us"] for row in group if row["call"] in ("fsync","fdatasync"))))
    post_tcl = [row for row in entries if row["start_us"] >= perf[0]]
    return entries, totals, edges_out, dict(traced_tids=len(traces), io_tids=sorted({row["tid"] for row in entries}),
                                           exit_us=exits[0][1], marker_tid=next(iter(owners)),
                                           tcl_perf_emitted_us=perf[0], other_fd_sync=other_sync,
                                           post_tcl_db_calls=dict(Counter(row["file"]+":"+row["call"] for row in post_tcl)),
                                           post_tcl_db_write_bytes=sum(row["requested"] for row in post_tcl))


def main(run, out):
    os.sched_setaffinity(0, {16})
    out.mkdir()
    manifest = json.loads((run / "manifest.json").read_text())
    expected = json.loads((HERE.parent / "pin_batch/results/formal/manifest.json").read_text())
    cli = expected["duck_sql"]
    common.fingerprint(Path(cli["path"]), cli["sha256"])
    entries, totals, markers = [], [], []
    for design, item in manifest["samples"].items():
        check(item["input"]["sha256"] == expected["inputs"][design]["sha256"], "wrong DEF")
        common.fingerprint(Path(item["log"]["path"]), item["log"]["sha256"])
        rows, sums, edges, stats = reduce_sample(run, out, design, item)
        entries.extend(rows)
        totals.extend(sums)
        markers.extend(edges)
        sql = ("SET threads=1; ATTACH '"+item["db"].replace("'","''")+"' AS stored (READ_ONLY); "
               "SELECT to_json([block_size,total_blocks,used_blocks,free_blocks]) FROM pragma_database_size() "
               "WHERE database_name='stored'")
        block, total, used, free = json.loads(subprocess.check_output([cli["path"], ":memory:", sql], text=True))
        check(block == int(item["env"].get("EDADB_DUCKDB_BLOCK_SIZE",262144)), "unexpected physical block size")
        item.update(stats, block_bytes=block, total_blocks=total, used_blocks=used, free_blocks=free)
    table(out / "events.tsv", entries)
    table(out / "summary.tsv", totals)
    table(out / "edges.tsv", markers)
    manifest.update(status="PASS", duck_sql=cli, sha256={path.name: common.sha(path) for path in out.iterdir()})
    common.save(out / "audit.json", manifest)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
