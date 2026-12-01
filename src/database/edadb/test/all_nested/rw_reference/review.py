"""Reject incomplete pairs and reproduce both absolute medians and paired differences."""
import csv
import json
import math
import statistics
import sys
from pathlib import Path


def review(folder):
    manifest = json.loads((folder / "manifest.json").read_text())
    with (folder / "samples.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    rounds = manifest["rounds"]
    modes = ("columns", "shadow", "idb_read", "chunk_write", "idb_write")
    samples = {}
    for row in rows:
        key = (row["design"], row["family"], row["mode"], int(row["round"]))
        if key in samples or not math.isfinite(float(row["ms"])) or float(row["ms"]) <= 0:
            raise ValueError(f"invalid sample {key}")
        samples[key] = float(row["ms"])
    required = {(design, family, mode, iteration) for design in ("filler", "routed_irt")
                for family in ("Instance", "Net") for mode in modes for iteration in range(rounds + 1)}
    if samples.keys() != required or any(value["checked_runs"] != (rounds + 1) * len(modes)
                                         for value in manifest["designs"].values()):
        raise ValueError("missing verified pairs")
    print("design/family\t" + "\t".join(modes) + "\tB-A ms\tC-B ms\tW-D ms\tD/W %\tD faster")
    median = statistics.median
    for design, family in sorted({key[:2] for key in samples}):
        stages = [[samples[design, family, mode, iteration] for iteration in range(1, rounds + 1)] for mode in modes]
        columns, shadow, idb_read, chunk, idb_write = stages
        deltas = [median(right - left for left, right in zip(first, second)) for first, second in (
            (columns, shadow), (shadow, idb_read), (chunk, idb_write))]
        share = median(100 * direct / product for direct, product in zip(chunk, idb_write))
        print(f"{design}/{family}\t" + "\t".join(f"{value:.2f}" for value in [*map(median, stages), *deltas, share])
              + f"\t{sum(direct < product for direct, product in zip(chunk, idb_write))}/{rounds}")
    if (folder / "batches.tsv").exists():
        with (folder / "batches.tsv").open() as stream:
            batch_rows = list(csv.DictReader(stream, delimiter="\t"))
        batch = {(row["design"], row["family"], row["batch"], int(row["round"])): float(row["ms"]) for row in batch_rows}
        expected = {(design, family, arm, iteration) for design, family, mode, iteration in required
                    if mode == "chunk_write" for arm in ("matched", "512")}
        if batch.keys() != expected or len(batch) != len(batch_rows) or not all(math.isfinite(v) and v > 0 for v in batch.values()):
            raise ValueError("invalid native batch sensitivity samples")
        print("design/family\tmatched ms\t512 ms\tpaired saving %\t512 faster")
        for design, family in sorted({key[:2] for key in expected}):
            regular, wide = ([batch[design, family, arm, iteration] for iteration in range(1, rounds + 1)]
                             for arm in ("matched", "512"))
            saving = median(100 * (1 - right / left) for left, right in zip(regular, wide))
            print(f"{design}/{family}\t{median(regular):.2f}\t{median(wide):.2f}\t{saving:.2f}"
                  + f"\t{sum(right < left for left, right in zip(regular, wide))}/{rounds}")


if __name__ == "__main__":
    review(Path(sys.argv[1]))
