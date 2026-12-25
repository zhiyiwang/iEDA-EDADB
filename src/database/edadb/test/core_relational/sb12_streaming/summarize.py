import argparse
import csv
import math
from pathlib import Path
from statistics import median


def summarize(path, methods, rounds):
    trials = [str(number) for number in range(1, rounds + 1)]
    expected = {(trial, method) for trial in ["verify", *trials] for method in methods}
    times = {}
    with path.open() as inputs:
        for row in csv.DictReader(inputs, delimiter="\t"):
            trial, method = row["round"], row["method"]
            key = trial, method
            if key not in expected or key in times:
                raise ValueError(f"{path}: unexpected or duplicate {key}")
            streams = 34 if method in ("stream", "raw", "view", "rawview") else 0
            counts = tuple(int(row[field]) for field in ("stream_count", "rows", "cells"))
            if counts != (streams, 7485660, 56551710):
                raise ValueError(f"{path}: wrong result counts for {key}")
            if trial == "verify" and int(row["digest"]) != 4619646822927761380:
                raise ValueError(f"{path}: wrong verification digest for {method}")
            duration = float(row["read_s"])
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError(f"{path}: invalid duration for {key}")
            times[key] = duration
    if expected != times.keys():
        raise ValueError(f"{path}: missing {expected - times.keys()}")

    for method in methods:
        durations = [times[trial, method] for trial in trials]
        changes = [100 * (1 - times[trial, method] / times[trial, methods[0]]) for trial in trials]
        wins = sum(change > 0 for change in changes)
        print(path.stem, method, f"{median(durations):.6f}", f"{median(changes):+.3f}",
              f"{wins}/{rounds}", sep="\t")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, nargs="?",
                        default=Path(__file__).resolve().parents[1] / "results/sb12-layers/streaming")
    data = parser.parse_args().directory
    print("batch\tmethod\tmedian_s\tpaired_reduction_pct\twins")
    summarize(data / "fetch.tsv", ["vector", "flat", "scan_copy", "scan_allow", "stream"], 5)
    summarize(data / "stream.tsv", ["stream", "raw", "view", "rawview"], 6)
