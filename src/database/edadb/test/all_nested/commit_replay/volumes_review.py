"""Verify the three-host result matrix and report medians without smoke runs or warmups."""
import csv
import itertools
import json
from pathlib import Path
from statistics import median
import sys


def report(root):
    for host, mode, drives in (("bean4", "screen", 2), ("cherry13", "screen", 1),
                               ("pomelo", "screen", 1), ("cherry13", "product", 1),
                               ("pomelo", "product", 1)):
        folder = root / host / mode
        with (folder / "samples.tsv").open() as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        keys = [(int(row["round"]), row["case"], int(row.get("drive", 0))) for row in rows]
        expected = set(itertools.product(range(7), ("filler", "routed_irt"), range(drives)))
        if mode == "product":
            expected.add((-1, "small", 0))
        assert len(rows) == len(expected) and set(keys) == expected
        meta = json.loads((folder / "manifest.json").read_text())
        assert meta["host"] == host and len(meta["mounts"]) == drives
        background = [json.loads(line) for line in (folder / "background.jsonl").read_text().splitlines()]
        assert set(row["round"] for row in background) == {key[0] for key in expected}
        for row in rows:
            assert abs(float(row["sync_ms"])-float(row["first_sync_ms"])-float(row["header_sync_ms"])) < 0.00001
            if mode == "product":
                assert 0 < float(row["sync_ms"]) < float(row["commit_ms"]) <= float(row["save_ms"])
        for case, drive in itertools.product(("filler", "routed_irt"), range(drives)):
            subset = [row for row,key in zip(rows,keys) if key[0]>0 and key[1:]==(case,drive)]
            fields = ["first_sync_ms", "header_sync_ms", "sync_ms"]
            fields += ["commit_ms", "save_ms", "table_ex_io_ms"] if mode == "product" else ["replay_commit_ms"]
            print(host, mode, case, drive, " ".join(
                f"{key}={median(float(row[key]) for row in subset):.3f}" for key in fields))
        if mode == "product":
            with (folder / "stages.tsv").open() as stream:
                stages = list(csv.DictReader(stream, delimiter="\t"))
            assert [(int(row["round"]), row["case"], 0) for row in stages] == keys
            for case in ("filler", "routed_irt"):
                group = [row for row in stages if row["case"] == case and int(row["round"]) > 0]
                ops = [int(row["write_including_commit_ns"]) - int(row["adapter_commit_ns"]) for row in group]
                assert min(ops) > 0
                print(host, case, *(f"{key[:-3]}_ms={median(int(row[key]) for row in group)/1e6:.3f}"
                                     for key in ("init_ns","create_ns")), f"write_ex_commit_ms={median(ops)/1e6:.3f}")
        print(host, mode, "background buckets (formal)", {
            name: max(row["devices"][name]["write_MiB_s"] for row in background if row["round"]>0)
            for name in background[0]["devices"]})


if __name__ == "__main__":
    report(Path(sys.argv[1]))
