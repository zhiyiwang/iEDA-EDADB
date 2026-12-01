"""Check cohort completeness and print medians and paired contrasts; round 0 is warmup."""
import argparse
import csv
from pathlib import Path
from statistics import median

parser = argparse.ArgumentParser()
parser.add_argument("commands", type=Path)
parser.add_argument("stages", type=Path)
args = parser.parse_args()

def samples(path, group, phase):
    groups = {}
    with path.open() as stream:
        for item in csv.DictReader(stream, delimiter="\t"):
            key = (item[group], item["phase"])
            index = int(item["round"])
            rows = groups.setdefault(key, {})
            assert index not in rows
            rows[index] = float(item["ms"])
    numbers = set(next(iter(groups.values())))
    assert numbers == set(range(max(numbers)+1)) and max(numbers) > 0
    assert all(set(values) == numbers for values in groups.values())
    print(phase, "formal rounds", len(numbers)-1)
    return {key:[values[index] for index in sorted(numbers-{0})] for key,values in groups.items()}

def describe(label, values):
    print(f"{label}: {median(values):.3f} [{min(values):.3f}, {max(values):.3f}]")

whole = samples(args.commands, "route", "whole")
stages = samples(args.stages, "appender", "diagnostic")
for key, values in (whole | stages).items():
    describe("/".join(key), values)
for phase in ("edadb_write","edadb_read"):
    before, after = whole["hybrid",phase], whole["append",phase]
    describe(phase+" paired speedup", [left/right for left,right in zip(before,after)])
    describe(phase+" paired ms saved", [left-right for left,right in zip(before,after)])
    describe(phase+" paired vs SQLite elapsed ratio", [left/right for left,right in zip(after, whole["sqlite",phase])])
    native = whole["native",phase.replace("edadb","native_def")]
    describe(phase+" paired vs native elapsed ratio", [left/right for left,right in zip(after,native)])
    print("faster pairs", sum(left>right for left,right in zip(before,after)), "/",len(before))
