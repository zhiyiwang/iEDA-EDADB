"""Summarize SB12 command stages, diagnostics, SQL replays or DataChunk measurements."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median
import subprocess
import sys

SAMPLES = Path(__file__).with_name("superblue12-five-rounds-20261210.tsv")
OUTPUT = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")


def records(path):
    pattern = "^(EDADB_STAGE|EDADB_DETAIL|ELAPSED_US|SB_SAMPLE|SB_DIRECT|SB_ROWS|ROUND_COMPLETE)|SB_TIME"
    lines = subprocess.check_output(["grep", "-aE", pattern, path], env={"LC_ALL": "C"}).decode().splitlines()
    if lines.count("ROUND_COMPLETE") != 1 or "Exit status: 0" not in path.with_suffix(".time").read_text():
        raise ValueError(f"incomplete run: {path}")
    return [line[line.index("SB_TIME"):].split("\t") if "SB_TIME\t" in line else line.split("\t") for line in lines]


def stages(lines, mode):
    timing = {}
    for row in lines:
        if row[0] in ("EDADB_STAGE", "EDADB_DETAIL"):
            if row[1] != mode or row[3] != "ns" or row[2] in timing:
                raise ValueError(row)
            timing[row[2]] = int(row[4])
    total, = [int(row[2]) * 1000 for row in lines if row[:2] == ["ELAPSED_US", "db_" + mode]]
    families = {key.split(".")[-1]: value for key, value in timing.items() if key.startswith("adapter.root.")}
    if len(families) != 15 or total < timing["command"]:
        raise ValueError("invalid timing boundaries")
    result = {"total": total, "init": timing["init"], "schema": timing["create"],
              "begin": timing.get("adapter.transaction.begin", 0), "roots": sum(families.values()),
              "commit": timing.get("adapter.transaction.commit", 0)}
    result["inside_other"] = timing["command"] - sum(result[key] for key in ("init", "schema", "begin", "roots", "commit"))
    result["outside"] = total - timing["command"]
    result.update({key: timing.get(key, 0) for key in ("schema.begin", "schema.tables", "schema.commit")})
    result.update({key: families[key] for key in ("Instance", "Net", "Pin", "SpecialNet")})
    if min(result.values()) < 0 or (mode == "write" and not result["commit"]):
        raise ValueError(result)
    return result


def baseline(directory):
    header = True
    for record in csv.DictReader(SAMPLES.read_text().splitlines(), delimiter="\t"):
        number, engine = record["round"], record["route"]
        if engine == "native":
            continue
        for mode in ("read", "write"):
            times = stages(records(directory / number / f"{engine}-{mode}.log"), mode)
            if times["total"] != int(record[mode + "_us"]) * 1000 or (
                mode == "write" and times["commit"] != int(record["design_commit_ns"])
            ):
                raise ValueError(f"mismatched batch {number} {engine}")
            if header:
                OUTPUT.writerow(["round", "backend", "mode", *[key + "_ns" for key in times]])
                header = False
            OUTPUT.writerow([number, engine, mode, *times.values()])


def diagnostic(directory, modes=("read", "write"), expected=None, output=OUTPUT, engines=("duckdb", "sqlite")):
    output.writerow(["backend", "mode", "kind", "operation", "calls", "samples", "seconds"])
    if expected is None:
        expected = next(csv.DictReader(SAMPLES.read_text().splitlines(), delimiter="\t"))["def_sha256"]
    if (directory / "control.log").exists():
        if hashlib.sha256((directory / "control.def").read_bytes()).hexdigest() != expected:
            raise ValueError("control DEF differs from native output")
        control = stages(records(directory / "control.log"), "read")
        for name, duration in control.items():
            output.writerow(["duckdb", "read", "control", name, "", "", f"{duration / 1e9:.9f}"])
    for engine in engines:
        if hashlib.sha256((directory / (engine + ".def")).read_bytes()).hexdigest() != expected:
            raise ValueError(f"{engine}: DEF differs from native output")
        for mode in modes:
            lines = records(directory / f"{engine}-{mode}.log")
            times = stages(lines, mode)
            for name, duration in times.items():
                output.writerow([engine, mode, "stage", name, "", "", f"{duration / 1e9:.9f}"])
            samples = {row[1]: (int(row[2]), int(row[3])) for row in lines if row[0] == "SB_SAMPLE"}
            hits = sum(pair[0] for pair in samples.values())
            if not hits or not samples["core"][0] or not samples["adapter"][0]:
                raise ValueError("missing probe samples")
            for name, (count, calls) in samples.items():
                output.writerow([engine, mode, "estimate", name, calls, count, f"{times['roots'] * count / hits / 1e9:.6f}"])
            durations, calls = Counter(), Counter()
            for row in lines:
                if row[0] != "SB_TIME":
                    continue
                name, elapsed, detail = row[1:4]
                labels = [name]
                if name == "Query":
                    labels = ["Query." + detail.split()[0].rstrip(";")]
                elif name in ("Flush", "Execute"):
                    table = detail if name == "Flush" else re.search(r' FROM "([^"]+)"', detail)[1]
                    labels.append(name + "." + table)
                for label in labels:
                    durations[label] += int(elapsed)
                    calls[label] += 1
            for name, duration in durations.items():
                output.writerow([engine, mode, "timer", name, calls[name], "", f"{duration / 1e9:.9f}"])
            trace = directory / f"{engine}-{mode}.sync"
            if trace.exists():
                entries = trace.read_text().splitlines()
                waits = re.findall(r"=\s+0\s+<([0-9.]+)>", "\n".join(entries))
                if not waits or len(waits) != len(entries):
                    raise ValueError(f"check sync trace manually: {trace}")
                output.writerow([engine, mode, "process", "sync", len(waits), "", f"{sum(map(float, waits)):.6f}"])


def split_read(directory, counts=None, expected=None, output=OUTPUT):
    if counts is None:
        counts = {"iRow": 2294, "iInstSD": 1287037, "iPinSD": 5908, "iSlotSD": 0, "iNetSD": 1293413}
    if expected is None:
        expected = next(csv.DictReader(SAMPLES.read_text().splitlines(), delimiter="\t"))["def_sha256"]
    parts = ("shadow", "order", "restore")
    columns = ["total", "init", "roots", *parts, "buildNet", "buildBus", "log"]
    columns.extend(f"{family}.{part}" for family in counts for part in parts)
    output.writerow(["round", "backend", *[key + "_ns" for key in columns], "def_sha256"])
    for number in range(1, 4):
        for engine in ("sqlite", "duckdb"):
            path = directory / f"{number}-{engine}.log"
            lines = records(path)
            times = stages(lines, "read")
            if {row[1]: int(row[2]) for row in lines if row[0] == "SB_ROWS"} != counts:
                raise ValueError(f"unexpected object counts: {path}")
            for row in lines:
                if row[0] == "SB_TIME":
                    _, part, elapsed, family = row
                    key = part if family == "-" else f"{family}.{part}"
                    if key in times:
                        raise ValueError(f"duplicate timer: {key}")
                    times[key] = int(elapsed)
            for part in parts:
                times[part] = sum(times[f"{family}.{part}"] for family in counts)
            if sum(times[part] for part in parts) > times["roots"]:
                raise ValueError(f"invalid timer boundaries: {path}")
            digest = hashlib.sha256(path.with_suffix(".def").read_bytes()).hexdigest()
            if digest != expected:
                raise ValueError(f"DEF mismatch: {path}")
            output.writerow([number, engine, *[times[key] for key in columns], digest])


def replay(directory):
    def visit(node):
        for child in node["children"]:
            yield child
            yield from visit(child)

    OUTPUT.writerow(["query", "table", "rows", "latency_s", "operator", "seconds"])
    for line in (directory / "queries.tsv").read_text().splitlines():
        number, rows, sql = line.split("\t", 2)
        profile = json.loads((directory / f"select-{number}.json").read_text())
        if profile["query_name"] != sql or profile["rows_returned"] != int(rows):
            raise ValueError(number)
        table = re.search(r' FROM "([^"]+)"', sql)[1]
        for node in visit(profile):
            OUTPUT.writerow([number, table, rows, profile["latency"], node["operator_name"].strip(), node["operator_timing"]])


def chunks(directory):
    lines = (directory / "chunk-read.txt").read_text().splitlines()
    if len(lines) != 19 or lines[0] != "v1.5.6":
        raise ValueError("expected three complete DuckDB v1.5.6 rounds")
    labels = ("scalar-row", "scalar-column", "vector-row", "vector-column")
    timings = [[] for label in labels]
    for number in range(3):
        start = 1 + 6 * number
        if not lines[start].startswith("query33 4767082 ") or not lines[start + 1].startswith(f"round {number + 1} blocks "):
            raise ValueError(f"unexpected sample order in round {number + 1}")
        for mode, series in enumerate(timings):
            index, elapsed, unit, per_value, scale, digest = lines[start + 2 + mode].split()
            seconds = float(elapsed)
            if (int(index) != mode or unit != "s" or scale != "ns/value" or digest != "4619646822927761380"
                    or not 0 < seconds < math.inf
                    or not math.isclose(seconds * 1e9 / 56551710, float(per_value), rel_tol=1e-5)):
                raise ValueError(f"invalid {labels[mode]} sample in round {number + 1}")
            series.append(seconds)
    OUTPUT.writerow(["mode", "median_s", "paired_speedup"])
    for label, series in zip(labels, timings):
        speedup = median(base / elapsed for base, elapsed in zip(timings[0], series))
        OUTPUT.writerow([label, f"{median(series):.3f}", f"{speedup:.2f}"])


if __name__ == "__main__":
    modes = {"baseline": baseline, "diagnostic": diagnostic, "replay": replay, "split-read": split_read,
             "recheck": lambda directory: diagnostic(directory, ("read",)), "chunks": chunks}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=modes)
    parser.add_argument("directory", type=Path)
    options = parser.parse_args()
    modes[options.mode](options.directory)
