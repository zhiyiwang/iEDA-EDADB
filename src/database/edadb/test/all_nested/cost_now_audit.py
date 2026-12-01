"""Offline only. 'capture /tmp/RUN' emits receipts; no arguments prints derived rows."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PREFIXES = ("EDADB_STAGE\t", "EDADB_DETAIL\t", "EDADB_PERF\t", "EDADB_BENCH_CONFIG\t",
            "COST_CLOSE\t", "BENCH_CHECKPOINT\t", "BENCH_TXN\t", "COMMIT_EVENT\t")


def receipt(log):
    data = log.read_bytes()
    return dict(log=str(log), sha256=sha256(data).hexdigest(),
                records=[line for line in data.decode(errors="replace").splitlines() if line.startswith(PREFIXES)])


def capture(raw):
    rows = json.loads((raw / "clocks.json").read_bytes())
    for row in rows:
        folder = raw / f"{row['index']}-{row['design']}"
        row.update(receipt(folder / (row["mode"] + ".log")))
    sync = {}
    with (HERE / "results/bench-sync-v1-b4/sync.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if (row["layout"], row["txn"], row["mib"]) == ("all", "single", "1"):
                source = receipt(Path(row["raw"]) / "write.log")
                assert source["sha256"] == row["write_log_sha256"]
                sync[row["design"]] = source
    return dict(rows=rows, earlier_sync=sync, close_so_sha256=sha256((raw / "close.so").read_bytes()).hexdigest())


def measured(row):
    mode = row["mode"]
    lines = row["records"]
    fields = [line.split("\t") for line in lines]
    assert lines.count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") == 1
    expected = ["BENCH_CHECKPOINT\t1.0 MiB", "BENCH_TXN\tBEGIN TRANSACTION;", "BENCH_TXN\tCOMMIT;"]
    assert [line for line in lines if line.startswith("BENCH_")] == (expected if mode == "write" else [])
    stages = {field[2]: int(field[4]) for field in fields if field[0] == "EDADB_STAGE"}
    assert stages["command"] == sum(stages[key] for key in ("init", "create", mode, "other"))
    detail = {field[2]: int(field[4]) / 1e6 for field in fields if field[0] == "EDADB_DETAIL"}
    assert all(field[5] == "1" for field in fields if field[0] == "EDADB_DETAIL")
    assert ("adapter.transaction.commit" in detail) == (mode == "write") and "schema.commit" not in detail
    close = [field for field in fields if field[0] == "COST_CLOSE"]
    assert [field[1] for field in close] == ["Connection", "Connection", "DuckDB"]
    perf, = [field for field in fields if field[0] == "EDADB_PERF"]
    assert perf[1] == "edadb_" + mode
    assert (fields.index(close[-1]) < fields.index(perf)) == (mode == "write")
    assert close[0] != close[1] and row["pinned_threads"] == 1 and row["timed_cpu"] == 2
    total = (row["exit_ns"] - row["release_ns"]) / 1e6
    tcl = int(perf[2]) / 1000
    init, create, data, other, command = (stages[key] / 1e6 for key in ("init", "create", mode, "other", "command"))
    roots = {key.split(".")[-1]: value for key, value in detail.items() if key.startswith("adapter.root.")}
    assert len(roots) == 15
    commit = detail.get("adapter.transaction.commit", 0)
    start, end = int(close[-2][2]), int(close[-1][3])
    close_ms = (end - start) / 1e6
    split = dict(init=init, create=create, commit=commit, **roots, data_residual=data-commit-sum(roots.values()),
                 final_close=close_ms, other_ex_close=other-(close_ms if mode == "write" else 0),
                 tcl_wrapper=tcl-command, outside_tcl_ex_close=total-tcl-(close_ms if mode == "read" else 0))
    assert min(split.values()) >= 0 and abs(sum(split.values()) - total) < 1e-6
    return dict(index=row["index"], design=row["design"], mode=mode, total=total, tcl=tcl,
                launch_to_go=(row["release_ns"]-row["launch_ns"])/1e6, launch_to_exit=row["launch_to_exit_ms"],
                data_ex_commit=data-commit, outside_tcl=total-tcl, close_end_to_exit=(row["exit_ns"]-end)/1e6,
                go_to_close_start_less_create_data=(start-row["release_ns"])/1e6-create-data, **split)


if __name__ == "__main__":
    if sys.argv[1:2] == ["capture"]:
        print(json.dumps(capture(Path(sys.argv[2]).resolve()), indent=2))
    else:
        evidence = json.loads((HERE / "cost_now_receipts.json").read_bytes())
        if sys.argv[1:2] == ["sync"]:
            print("design\topen_db_fsync_ms\tcommit_db_fsync_1_ms\tcommit_db_fsync_2_ms\tquery_commit_ms\tcommit_sync_pct")
            for design, item in evidence["earlier_sync"].items():
                events = [line.split("\t") for line in item["records"] if line.startswith("COMMIT_EVENT\t")]
                init, first, second, query = events
                assert [field[1] for field in events] == ["fsync", "fsync", "fsync", "Query(COMMIT;)"]
                assert len({field[2] for field in events}) == 1 and all(field[-2] == "0" for field in events)
                assert all(field[-1] == str(Path(item["log"]).with_name("design.db")) for field in events[:3])
                assert int(init[4]) < int(query[3]) <= int(first[3]) < int(first[4]) <= int(second[3]) < int(second[4]) <= int(query[4])
                assert item["records"].index("\t".join(init)) < item["records"].index("BENCH_CHECKPOINT\t1.0 MiB")
                durations = [(int(field[4])-int(field[3]))/1e6 for field in events]
                print(design, *(f"{value:.6f}" for value in durations), f"{100*sum(durations[1:3])/durations[3]:.3f}", sep="\t")
        else:
            rows = [measured(row) for row in evidence["rows"]]
            assert len(rows) == 8
            print(*rows[0], sep="\t")
            for row in rows:
                print(*(f"{row[key]:.6f}" if isinstance(row[key], float) else row[key] for key in rows[0]), sep="\t")
