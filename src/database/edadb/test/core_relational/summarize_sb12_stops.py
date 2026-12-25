"""Validate read receipts and reduce same-round contrasts; do not combine D and R times."""
import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from run_sb12_stops import CASES, ENGINES, FULL, HERE, check_digests, executable, family_stage, queries, query_hash
from run_sb12_replay import STEPS
from paired_dataset import (CELLS, DIGEST, INSTANCE_SQL, INSTANCES, IO, NATIVE, NETS, NULLS, PIN_SQL,
                            QUERY_HASH, REFS, ROUTES, ROUTE_FIELDS, ROW_COUNT, ROWS, STRING_BYTES, TEST10)


def indexed(folder, name, keys):
    result = {}
    with (folder / name).open() as stream:
        for item in csv.DictReader(stream, delimiter="\t"):
            key = tuple(item[field] for field in keys)
            if key in result:
                raise ValueError(f"duplicate {name}: {key}")
            result[key] = item
    return result


def command_parts(row, samples):
    total, command, init, read, roots = (int(row[field + "_ns"]) for field in ("total", "command", "init", "read", "roots"))
    parts = {"init": init, "other_roots": roots, "inside_other": command - init - roots}
    if not roots <= read <= command - init:
        raise ValueError("invalid read boundaries")
    for family in ("Instance", "Net"):
        root = int(row[family.lower() + "_ns"])
        parts["other_roots"] -= root
        if not samples:
            parts[family] = root
            continue
        sample = samples[family]
        if int(sample["root_ns"]) != root:
            raise ValueError(f"inconsistent {family} timer")
        for field in ("load", "sort", "restore"):
            parts[family + "." + field] = int(sample[field + "_ns"])
        parts["inside_other"] += root - int(sample["window_ns"])
    parts["outside"] = total - command
    if samples:
        for call in ("buildNet", "buildBus", "log"):
            parts[call] = int(row[call + "_ns"])
            parts["outside"] -= parts[call]
    if min(parts.values()) < 0 or sum(parts.values()) != total:
        raise ValueError("invalid command breakdown")
    return parts


def summarize(root, replay, rn_rounds=None):
    commands = indexed(root, "commands.tsv", ("backend", "round", "case"))
    families = indexed(root, "families.tsv", ("backend", "round", "case", "family"))
    rounds = [str(number + 1) for number in range(rn_rounds or 5)]
    if not rn_rounds:
        database = indexed(replay, "db.tsv", ("backend", "round", "variant"))
        statements = indexed(replay, "sql.tsv", ("backend", "round", "variant", "query"))
        if (len(database), len(statements)) != (55, 55 * len(ROWS)):
            raise ValueError("incomplete SQL replay")
    paired = not rn_rounds and any("field_mode" in row for row in database.values())
    if paired:
        checked = indexed(replay, "db-verify.tsv", ("backend", "round", "variant"))
        originals = indexed(replay, "original.tsv", ("round", "route"))
        stages = indexed(replay, "stages.tsv", ("round", "backend", "mode"))
        snapshots = indexed(replay, "databases.tsv", ("round", "backend"))
        if (len(checked), len(originals), len(stages), len(snapshots)) != (25, 20, 20, 10):
            raise ValueError("incomplete verification or original run")
    expected_sizes = (26, 40) if rn_rounds else (27, 42)
    if (len(commands), len(families)) != tuple(count * len(rounds) for count in expected_sizes):
        raise ValueError("incomplete iEDA run")
    modes = {sample.get("stop_mode", "verify") for sample in families.values()}
    if len(modes) != 1 or not modes <= {"perf", "verify"}:
        raise ValueError("mixed or invalid M9 R/N modes")
    stop_mode = modes.pop()
    tagged = "stop_mode" in next(iter(families.values()))
    native = NATIVE
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(["backend", "scope", "case", "median_s", "previous", "median_delta_s",
                     "median_delta_pct", "min_delta_s", "max_delta_s", "slower_rounds", "direct_s"]
                    + (["stop_mode", "rounds"] if tagged else []))
    binaries, hashes = {}, {}
    if paired:
        if stop_mode != "perf":
            raise ValueError("expected perf R/N samples")
        for number in rounds:
            for route in ("native", "reopened", *ENGINES):
                reference = originals[number, route]
                if reference["def_sha256"] != native or not int(reference["bytes"]):
                    raise ValueError(f"wrong original output: {number} {route}")
                binary = reference["binary_sha256"]
                if originals["1", route if route in ENGINES else "sqlite"]["binary_sha256"] != binary:
                    raise ValueError(f"original binary changed: {number} {route}")
                if route in ENGINES:
                    snapshot = snapshots[number, route]
                    if not snapshot["before_sha256"] == reference["output_sha256"] == snapshot["after_sha256"]:
                        raise ValueError(f"different database: {number} {route}")
                for mode in ("read", "write"):
                    total = int(reference[mode + "_ns"])
                    if total <= 0:
                        raise ValueError(f"invalid original timing: {number} {route} {mode}")
                    if route in ENGINES:
                        row = stages[number, route, mode]
                        parts = ("init", "schema", "begin", "roots", "commit", "inside_other", "outside")
                        if total != int(row["total_ns"]) or total != sum(int(row[key + "_ns"]) for key in parts):
                            raise ValueError(f"original stages mismatch: {number} {route} {mode}")

    def emit(scope, label, times, previous="-", base=None, direct=None):
        fields = [engine, scope, label, median(times), previous]
        if base is not None:
            delta = [value - ref for value, ref in zip(times, base, strict=True)]
            percent = [100 * diff / ref for diff, ref in zip(delta, base, strict=True)]
            fields += [median(delta), median(percent), min(delta), max(delta), sum(diff > 0 for diff in delta)]
        else:
            fields += ["-"] * 5
        fields.append(median(direct) if direct else "-")
        if tagged:
            if scope.startswith("SQL"):
                fields.append("verify" if scope == "SQL.verify" else "perf" if paired else "-")
            else:
                fields.append("-" if scope.startswith("original.") or scope == "full.baseline" or label == "baseline" else stop_mode)
            fields.append(len(times))
        writer.writerow([f"{item:.6f}" if isinstance(item, float) else item for item in fields])

    for engine in ENGINES:
        extra = ("vector",) if engine == "duckdb" and not rn_rounds else ()
        sql = queries(engine)
        if len(sql) != len(ROWS) or query_hash(sql) != QUERY_HASH[engine]:
            raise ValueError("SQL manifest changed")
        for number in rounds:
            for case in CASES + extra:
                key = engine, number, case
                row = commands[key]
                binary = (engine, executable(case))
                if binaries.setdefault(binary, row["binary_sha256"]) != row["binary_sha256"]:
                    raise ValueError(f"binary changed: {key}")
                if row["def_sha256"] != (native if case in FULL else "-"):
                    raise ValueError(f"DEF mismatch: {key}")
                if int(row["vector_cells"]) != (REFS * 3 if case == "vector" else 0):
                    raise ValueError(f"invalid vector count: {key}")
                post_times = [int(row[field + "_ns"]) for field in ("buildNet", "buildBus", "log")]
                if any(value <= 0 if case in ("r5", "vector") else value != 0 for value in post_times):
                    raise ValueError(f"wrong postprocessing: {key}")
                if case == "baseline":
                    continue
                expected = sql[:INSTANCE_SQL] if case.startswith("inst") else sql
                if (int(row["sql_count"]), row["sql_sha256"]) != (len(expected), query_hash(expected)):
                    raise ValueError(f"invalid Ordered SQL: {key}")
                for family in (("Instance",) if case.startswith("inst") else ("Instance", "Net")):
                    part = families[(*key, family)]
                    instance = family == "Instance"
                    stage = family_stage(family, case)
                    if (int(part["stage"]), int(part["ordered"]), int(part["sort_ns"]) > 0,
                            int(part["restore_ns"]) > 0) != (stage, int(stage >= 3), stage >= 3, stage == 4):
                        raise ValueError(f"wrong stop: {key} {family}")
                    counts = tuple(int(part[field]) for field in ("rows", "refs", "io"))
                    if counts != ((INSTANCES, 0, 0) if instance else (NETS, REFS, IO)):
                        raise ValueError(f"wrong counts: {key}")
                    if TEST10 and not instance and tuple(int(row[name]) for name in ROUTE_FIELDS) != ROUTES:
                        raise ValueError(f"wrong route counts: {key}")
                    check_digests(part, family, case, stop_mode)
                    for field in ("digest", "pin_digest"):
                        value = part[field]
                        if value != "0" and hashes.setdefault((family, field), value) != value:
                            raise ValueError(f"checksum mismatch: {key} {field}")
                    duration = sum(int(part[field]) for field in ("load_ns", "sort_ns", "restore_ns"))
                    if (duration != int(part["window_ns"]) or duration > int(part["root_ns"])
                            or int(part["load_ns"]) <= 0 or min(int(part["sort_ns"]), int(part["restore_ns"])) < 0):
                        raise ValueError(f"invalid timer: {key}")
            if rn_rounds:
                continue
            for variant in STEPS[:5] + extra:
                key = engine, number, variant
                result = database[key]
                counts = [int(statements[(*key, str(query))]["rows"]) for query in range(1, len(ROWS) + 1)]
                if counts != ([0] * len(ROWS) if variant == "prepare" else ROWS) or sum(counts) != int(result["rows"]):
                    raise ValueError(f"wrong replay rows: {key}")
                if paired and (result["field_mode"] != "perf" or result["digest"] != "-"):
                    raise ValueError(f"unexpected D performance mode: {key}")
                if variant in ("scalar", "borrowed", "vector"):
                    control = checked[key] if paired else result
                    if control["digest"] != str(DIGEST) or control.get("field_mode", "verify") != "verify":
                        raise ValueError(f"different replay digest: {key}")
                    for part in (control, result):
                        limits = ("rows", "cells", "nulls", "string_bytes")
                        if tuple(int(part[name]) for name in limits) != (ROW_COUNT, CELLS, NULLS, STRING_BYTES):
                            raise ValueError(f"different replay counts: {key}")

        for query in (() if rn_rounds else (None, str(INSTANCE_SQL), str(PIN_SQL))):
            results = {}
            for variant in STEPS[:5] + extra:
                if query:
                    results[variant] = [int(statements[engine, number, variant, query]["elapsed_ns"]) / 1e9
                                        for number in rounds]
                else:
                    results[variant] = [float(database[engine, number, variant]["read_s"]) for number in rounds]
            previous = "-"
            for variant, times in results.items():
                emit("SQL" + (query or ".all"), variant, times, previous, results.get(previous))
                previous = variant

        def family_times(family, case, field):
            return [int(families[engine, number, case, family][field]) / 1e9 for number in rounds]

        for family, prefix in (("Instance", "inst"), ("Net", "net")):
            previous, base = "-", None
            for stage in range(5):
                case = prefix + str(stage) if stage < 4 else "r4"
                times = family_times(family, case, "window_ns")
                field = {3: "sort_ns", 4: "restore_ns"}.get(stage)
                direct = family_times(family, "r4", field) if field else None
                emit(family, case, times, previous, base, direct)
                previous, base = case, times
        previous, base = "-", None
        for case in ("pin0", "pin1", "net2"):
            times = family_times("Net", case, "load_ns")
            emit("NetPinRef", case, times, previous, base)
            previous, base = case, times
        totals = {case: [int(commands[engine, number, case]["total_ns"]) / 1e9 for number in rounds]
                  for case in ("baseline", "r4", "r5") + extra}
        post = [sum(int(commands[engine, number, "r5"][name + "_ns"]) for name in ("buildNet", "buildBus", "log"))
                / 1e9 for number in rounds]
        emit("command", "baseline", totals["baseline"])
        emit("command", "r4", totals["r4"])
        emit("command", "r5", totals["r5"], "r4", totals["r4"], post)
        emit("instrumentation", "r5", totals["r5"], "baseline", totals["baseline"])
        if paired:
            for mode in ("read", "write"):
                def elapsed(route):
                    return [int(originals[number, route][mode + "_ns"]) / 1e9 for number in rounds]
                reference = elapsed(engine)
                emit("original." + mode, engine, reference, "native", elapsed("native"))
                if mode == "read":
                    emit("original.read", "baseline", totals["baseline"], "original", reference)
                    emit("original.read", "r5", totals["r5"], "original", reference)
            for variant in ("borrowed", "scalar") + extra:
                keys = [(engine, number, variant) for number in rounds]
                emit("SQL.verify", variant, [float(checked[key]["read_s"]) for key in keys],
                     "perf", [float(database[key]["read_s"]) for key in keys])
        if "init_ns" in commands[engine, "1", "baseline"]:
            for case in ("baseline", "r5"):
                breakdown = []
                for number in rounds:
                    key = engine, number, case
                    samples = {} if case == "baseline" else {
                        family: families[(*key, family)] for family in ("Instance", "Net")}
                    breakdown.append(command_parts(commands[key], samples))
                for part in breakdown[0]:
                    emit("full." + case, part, [sample[part] / 1e9 for sample in breakdown])
        if extra:
            emit("command", "vector", totals["vector"], "r5", totals["r5"])
            emit("Net.load", "vector", family_times("Net", "vector", "load_ns"), "r5",
                 family_times("Net", "r5", "load_ns"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("replay", type=Path, nargs="?")
    parser.add_argument("--rn-rounds", type=int, choices=(1, 5), help="Only baseline and R/N receipts")
    args = parser.parse_args()
    summarize(args.root, args.replay or args.root, args.rn_rounds)
