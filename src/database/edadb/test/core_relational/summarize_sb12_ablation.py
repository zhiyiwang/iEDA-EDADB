"""Recompute the SB12 read report from the five serial rounds, pairing before aggregation."""
import argparse
import csv
from pathlib import Path
from statistics import median
import sys

from run_sb12_methods import ENGINES, HERE


def rows(root, name):
    with (root / (name + ".tsv")).open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def collect(records, backend, metric, variant, **where):
    selected = [row for row in records if row["backend"] == backend
                and row.get("variant", row.get("method")) == variant
                and all(row[field] == value for field, value in where.items())]
    selected.sort(key=lambda row: int(row["round"]))
    if [row["round"] for row in selected] != ["1", "2", "3", "4", "5"]:
        raise ValueError(f"need exactly five paired samples: {backend}, {variant}, {metric}, {where}")
    if metric == "column":
        if variant == "m6":
            return [float(row["read_s"]) * int(row["hits"]) / int(row["samples"]) for row in selected]
        metric = "exclusive_ns"
    scale = 1e9 if metric.endswith("_ns") else 1
    return [float(row[metric]) / scale for row in selected]


def pin_samples(root):
    pins, vector = rows(root, "pins"), rows(root, "pin-vector")
    if len(pins) != 30 or len(vector) != 10:
        raise ValueError("expected 30 Net loads and ten paired full reads")
    manifest = HERE / "results/sb12-layers/read-inputs.sha256"
    native, = [line.split()[0] for line in manifest.read_text().splitlines() if line.endswith("/native.def")]
    checksums = set()
    binaries = {}
    for record in pins + vector:
        method = record["method"]
        key = record["backend"], method
        if binaries.setdefault(key, record["binary_sha256"]) != record["binary_sha256"]:
            raise ValueError(f"binary changed: {key}")
        if (record["nets"], record["refs"]) != ("1293413", "4767082"):
            raise ValueError(f"invalid Net counts: {key}")
        if method != "n0":
            checksums.add(record["digest"])
        complete = method in ("n2", "n2-vector")
        if record["def_sha256"] != (native if complete else "-"):
            raise ValueError(f"invalid DEF: {key}")
        if complete and not (0 < int(record["load_ns"]) + int(record["sort_ns"]) +
                             int(record["restore_ns"]) <= int(record["total_ns"])):
            raise ValueError(f"invalid time boundaries: {key}")
    if len(checksums) != 1 or "0" in checksums:
        raise ValueError("decoded pin references differ")
    for record in vector:
        expected = 3 * int(record["refs"]) if record["method"] == "n2-vector" else 0
        if int(record["vector_cells"]) != expected:
            raise ValueError("unexpected number of vector reads")
    return pins, vector


def report(root, output, pin_only=False):
    writer = csv.writer(output, delimiter="\t", lineterminator="\n")
    writer.writerow(["backend", "scope", "variant", "median_s", "min_s", "max_s", "reference",
                     "median_delta_s", "median_delta_pct", "slower_rounds", "min_delta_s", "max_delta_s"])

    def emit(scope, variant, values, reference="", base=None):
        summary = [engine, scope, variant, median(values), min(values), max(values), reference]
        if base is not None:
            deltas = [value - ref for value, ref in zip(values, base)]
            percentages = [100 * delta / ref for delta, ref in zip(deltas, base)]
            summary.extend([median(deltas), median(percentages), sum(delta > 0 for delta in deltas),
                            min(deltas), max(deltas)])
        else:
            summary.extend(["-"] * 5)
        writer.writerow([f"{value:.6f}" if isinstance(value, float) else value for value in summary])

    if pin_only:
        pins, vector = pin_samples(root)
        for engine in ENGINES:
            load = {method: collect(pins, engine, "load_ns", method) for method in ("n0", "n1", "n2")}
            emit("Net.load", "n0", load["n0"])
            emit("Net.load", "n1", load["n1"], "n0", load["n0"])
            emit("Net.load", "n2", load["n2"], "n1", load["n1"])
            for stage in ("sort", "restore"):
                emit("Net." + stage, "n2", collect(pins, engine, stage + "_ns", "n2"))
        engine = "duckdb"
        for stage in ("load", "sort", "restore", "total"):
            baseline = collect(vector, engine, stage + "_ns", "n2")
            direct = collect(vector, engine, stage + "_ns", "n2-vector")
            emit("pair." + stage, "n2", baseline)
            emit("pair." + stage, "n2-vector", direct, "n2", baseline)
        return

    commands, probes, database, sql, net = [rows(root, name) for name in ("commands", "probes", "db", "sql", "net")]
    if list(map(len, (commands, probes, database, sql, net))) != [30, 180, 75, 2550, 40]:
        raise ValueError("incomplete results")
    hashes = {row["def_sha256"] for row in commands}
    if len(hashes) != 1 or not all(row["def_sha256"] in hashes for row in net if row["method"] == "restore"):
        raise ValueError("inconsistent exported DEF")
    for engine in ENGINES:
        for metric in ("total_ns", "roots_ns", "Net_ns"):
            baseline = collect(commands, engine, metric, "baseline")
            scope = "iEDA." + metric.removesuffix("_ns")
            emit(scope, "baseline", baseline)
            for method in ("m6", "m7"):
                emit(scope, method, collect(commands, engine, metric, method), "baseline", baseline)
        for op in ("step" if engine == "sqlite" else "statement", "column"):
            for method in ("m6", "m7"):
                emit("iEDA." + op, method, collect(probes, engine, "seconds", method, operation=op))
        for source, scope, metric, condition in ((database, "34SQL", "read_s", {}),
                                                  (sql, "SQL33", "elapsed_ns", {"query": "33"})):
            phases = ("prepare", "cursor", "nulls", "borrowed", "scalar", "m6", "m7")
            if engine == "duckdb":
                phases += ("vector",)
            times = {stage: collect(source, engine, metric, stage, **condition) for stage in phases}
            emit(scope, "prepare", times["prepare"])
            for variant, base in zip(phases[1:5], phases[:4]):
                emit(scope, variant, times[variant], base, times[base])
            for variant in phases[5:]:
                emit(scope, variant, times[variant], "scalar", times["scalar"])
            increment = [full - cursor for full, cursor in zip(times["scalar"], times["cursor"])]
            emit(scope + ".column", "m9", increment)
            if scope == "34SQL":
                for method in ("m6", "m7"):
                    emit(scope + ".column", method, collect(database, engine, "column", method))
        previous = None
        reference = ""
        for method in ("keys", "shadow", "sorted", "restore"):
            values = collect(net, engine, "Net_ns", method)
            emit("ordinary_Net", method, values, reference, previous)
            previous, reference = values, method


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--pins", action="store_true", help="Summarize NetPinRef loads and paired vector reads")
    args = parser.parse_args()
    report(args.root, sys.stdout, args.pins)
