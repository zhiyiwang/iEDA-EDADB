"""Join measured intervals by containment, reconcile kernel traces, archive small raw files."""
import csv
import json
from pathlib import Path
import re
import shutil
import sys
from collections import defaultdict
from commit_run import common

SCHEMA, DESIGN = "schema.commit", "adapter.transaction.commit"
QUERY = "Query(COMMIT;)"
FIELDS = "kind tid begin end cpu queue voluntary preempted fd result path".split()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def tsv(path, rows):
    with path.open("x") as stream:
        writer = csv.DictWriter(stream, rows[0], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_events(log):
    events, bounds = [], defaultdict(list)
    for line in log.read_text().splitlines():
        parts = line.split("\t")
        if parts[0] == "COMMIT_EVENT":
            kind, *values, path = parts[1:]
            row = dict(zip(FIELDS, [kind, *map(int, values), path], strict=True))
            row["wall"] = row["end"] - row["begin"]
            check(row["result"] == 0 and row["wall"] > 0, line)
            events.append(row)
        if parts[0] == "COMMIT_BOUND":
            bounds[parts[1]].append(tuple(map(int, parts[2:])))
    return sorted(events, key=lambda row: row["begin"]), bounds


def measure(log):
    events, bounds = read_events(log)
    _, timers = common.parse(log, "write", True)
    queries = [row for row in events if row["kind"] == QUERY]
    check(len(queries) == 2 and bounds.keys() == {SCHEMA, DESIGN}, log)
    summaries, previous_end = [], 0
    for stage, query in zip([SCHEMA, DESIGN], queries):
        (enter, owner, begin), (leave, same, end) = bounds[stage]
        detail, calls = timers["DETAIL", stage]
        check((enter, leave, calls) == (1, 0, 1) and owner == same == query["tid"]
              and previous_end < begin <= query["begin"] < query["end"] <= end
              and detail >= query["wall"], (stage, log))
        previous_end = end
        query["stage"] = stage
        sync = [row for row in events if row["kind"] != QUERY and
                row["begin"] < query["end"] and query["begin"] < row["end"]]
        for row in sync:
            check(query["begin"] <= row["begin"] < row["end"] <= query["end"], ("straddled Query", row))
            row["stage"] = stage
        caller = [row for row in sync if row["tid"] == owner]
        sync_offcpu = sum(row["wall"] - row["cpu"] for row in caller)
        sync_blocked = sync_offcpu - sum(row["queue"] for row in caller)
        summaries.append(dict(stage=stage, tid=owner, stage_enter=begin, stage_exit=end, stage_ns=detail,
            query_ns=query["wall"], caller_cpu_ns=query["cpu"], caller_runqueue_ns=query["queue"],
            fsync_calls=sum(row["kind"] == "fsync" for row in sync),
            fsync_ns=sum(row["wall"] for row in sync if row["kind"] == "fsync"),
            fdatasync_calls=sum(row["kind"] == "fdatasync" for row in sync),
            fdatasync_ns=sum(row["wall"] for row in sync if row["kind"] == "fdatasync"),
            other_tid_calls=len(sync)-len(caller), caller_sync_offcpu_ns=sync_offcpu,
            caller_sync_blocked_est_ns=sync_blocked,
            unattributed_ns=query["wall"]-query["cpu"]-query["queue"]-sync_blocked))
    for row in events:
        row.setdefault("stage", "outside")
    return events, summaries


def reconcile(directory, events):
    kernel = {}
    spawned = set()
    for path in sorted(directory.glob("kernel.*")):
        tid = int(path.suffix[1:])
        calls = []
        for line in path.read_text().splitlines():
            if "clone" in line:
                child = re.search(r" = (\d+) <", line)
                if child:
                    spawned.add(int(child[1]))
            elif re.search(r"\b(fsync|fdatasync)\(", line):
                match = re.fullmatch(r"[\d.]+ (fsync|fdatasync)\((\d+)<([^>]+)>\) = (\d+) <([\d.]+)>", line)
                check(match, line)
                kind, fd, name, result, _ = match.groups()
                calls.append((kind, int(fd), name, int(result)))
        kernel[tid] = calls
    owner, = {row["tid"] for row in events if row["kind"] == QUERY}
    check(set(kernel) == {owner} | spawned, "missing per-TID trace")
    observed = defaultdict(list)
    for row in events:
        if row["kind"] != QUERY:
            observed[row["tid"]].append(tuple(row[key] for key in ("kind", "fd", "path", "result")))
    check({tid: calls for tid, calls in kernel.items() if calls} == dict(observed), "kernel/probe mismatch")
    return dict(traced_tids=sorted(kernel), sync_by_tid={tid: len(calls) for tid, calls in observed.items()})


def main(primary, traced, stack, out):
    out.mkdir()
    raw = out / "raw"
    raw.mkdir()
    rows, samples, audit = [], [], {}
    for batch, directory in [("primary", primary), ("trace", traced)]:
        manifest = json.loads((directory / "run.json").read_text())
        shutil.copyfile(directory / "run.json", raw / f"{batch}.json")
        repeats = 3 if batch == "primary" else 1
        check([item["sample"] for item in manifest["samples"]] ==
              [f"{role}-{index+1}" for role in ("control", "candidate") for index in range(repeats)], batch)
        for item in manifest["samples"]:
            sample = item["sample"]
            base = directory / sample
            name = f"{batch}-{sample}"
            log = base / "run.log"
            common.fingerprint(log, item["log"]["sha256"])
            shutil.copyfile(log, raw / f"{name}.log")
            events, summaries = measure(log)
            rows.extend(dict(batch=batch, sample=sample, **row) for row in events)
            samples.extend(dict(batch=batch, sample=sample, **row) for row in summaries)
            if batch == "trace":
                audit[name] = reconcile(base, events)
                with (raw / f"{name}.strace").open("x") as stream:
                    for tid in audit[name]["traced_tids"]:
                        print(f"== kernel.{tid} ==", file=stream)
                        stream.write((base / f"kernel.{tid}").read_text())
    shutil.copyfile(stack / "stacks.txt", raw / "candidate-stack.strace")
    shutil.copyfile(stack / "run.log", raw / "candidate-stack.log")
    tsv(out / "events.tsv", rows)
    tsv(out / "samples.tsv", samples)
    common.save(out / "audit.json", dict(status="PASS", kernel=audit, sha256={
        str(path.relative_to(out)): common.sha(path) for path in sorted(out.rglob("*")) if path.is_file()}))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
