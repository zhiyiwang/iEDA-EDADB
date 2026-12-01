"""Recompute the published split without running a product or DuckDB process."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--local", action="store_true", help="also verify frozen /tmp sources, binaries and full logs")
local = parser.parse_args().local


def digest(path):
    check = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            check.update(block)
    return check.hexdigest()


def verify(receipt):
    assert digest(receipt["path"]) == receipt["sha256"], receipt


formal = json.loads((here / "results/bench-timing-v1-b4/manifest.json").read_bytes())
assert formal["binary"]["sha256"] == "f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0"
assert digest(here / "init_cost_product.json") == "78f38f5cd0e1ebc39cd03b09e56b1eb3e1f6f8a4851d497eaeb4bd37ce6d6c5d"
assert digest(here / "init_cost_controls.tsv") == "8b6ddb55e6b03f203926b23f2f64f0e47bdbbd4760ca90decbc4991588881414"
rows = json.loads((here / "init_cost_product.json").read_bytes())
assert [row["design"] for row in rows] == ["filler", "routed_irt", "filler", "filler"]
prior = json.loads((here / "cost_now_receipts.json").read_bytes())["rows"]
sdk, = (item for item in formal["tools"] if item["path"].endswith("/libduckdb.so"))
if local:
    for receipt in [formal["binary"], formal["build"], formal["gate"], formal["driver"], sdk]:
        verify(receipt)
    build = json.loads(Path(formal["build"]["path"]).read_bytes())
    source = Path(formal["binary"]["path"]).parent / "source"
    for name in ("src/database/manager/builder/def_builder/def_read_edadb.cpp", "src/database/edadb/idb/edadb_idb_init.cpp"):
        assert digest(source / name) == build["sources"][name]
    for name in ("include/edadb.h", "include/edadb/backend/duckdb/DbManager4Duckdb.h", "include/edadb/DbTableDefCatalog.h"):
        assert digest(source / "src/database/edadb/core" / name) == build["snapshot"][name]

parts = defaultdict(list)
print("product ms: stage, ctor, connection, set, verify, uninstrumented remainder")
for row in rows:
    design = row["design"]
    lines = [line.split("\t") for line in row["records"]]
    stage, = [int(fields[-1]) for fields in lines if fields[:3] == ["EDADB_STAGE", "read", "init"]]
    calls = [fields for fields in lines if fields[0] == "INIT_CALL"]
    assert [fields[1] for fields in calls] == ["open", "connection", "set", "verify"]
    assert ["INIT_SOURCE", row["db"]["path"], sdk["path"], "1"] in lines
    assert ["EDADB_BENCH_CONFIG", "duckdb", "threads", "1"] in lines
    stamps = [int(value) for fields in calls for value in fields[2:]]
    assert row["clocks"]["release_ns"] < stamps[0] and stamps == sorted(set(stamps)) and stamps[-1] < row["clocks"]["exit_ns"]
    times = [int(end) - int(start) for _, _, start, end in calls]
    remainder = stage - sum(times)
    assert remainder > 0
    parts[design].append([value / 1e6 for value in [stage, *times, remainder]])
    print(row["index"], design, *(f"{value:.3f}" for value in parts[design][-1]))
    if local:
        for key in ["log", "original", "db", "probe"]:
            verify(row[key])
        log = Path(row["log"]["path"]).read_text().splitlines()
        assert all(line in log for line in row["records"])
        expected = 2604 if design == "filler" else 1460
        assert f"Instance :  number : {expected}" in log and "Nets :  number : 677" in log
        write_log = Path(row["original"]["path"]).with_name("write.log")
        writer, = (item for item in prior if item["log"] == str(write_log))
        assert digest(write_log) == writer["sha256"]
        assert "Read DEF file : " + formal["inputs"][design]["path"] in write_log.read_text().splitlines()
for design, values in parts.items():
    print("mean", design, *(f"{mean(column):.3f}" for column in zip(*values)))

controls = defaultdict(dict)
with (here / "init_cost_controls.tsv").open() as stream:
    for row in csv.DictReader(stream, delimiter="\t"):
        name, mode, block = row["design"], row["mode"], int(row["round"])
        assert row["version"] == "v1.5.6" and int(row["threads_before_set"]) == (1 if mode == "early" else 40)
        assert int(row["tables_after"]) == (0 if name == "empty" else 15)
        assert name == "empty" or any(item["db"]["path"] == row["path"] and item["design"] == name for item in rows)
        bucket = controls[name, mode]
        assert block not in bucket
        bucket[block] = [int(row[key]) / 1e6 for key in
                         ("config_ns", "open_ns", "connection_ns", "observe_ns", "set_ns", "verify_ns")]
assert len(controls) == 6
print("control mean ms: config, ctor, connection, thread observation, set, verify, total")
for (design, mode), by_block in controls.items():
    assert sorted(by_block) == list(range(1, 7))
    print(design, mode, *(f"{mean(column):.3f}" for column in zip(*by_block.values())),
          f"{mean(map(sum, by_block.values())):.3f}")
for design in ("filler", "routed_irt", "empty"):
    paired = [sum(controls[design, "default"][block]) - sum(controls[design, "early"][block]) for block in range(1, 7)]
    print(design, "paired default-minus-early mean/min/max ms", *(f"{value:.3f}" for value in (mean(paired), min(paired), max(paired))))
