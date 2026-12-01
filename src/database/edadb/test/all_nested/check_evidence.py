"""Archive immutable manifests and concise receipts; preflight catalogs are independently reopened under timing locks."""
import argparse
from contextlib import ExitStack
import fcntl
import gzip
import hashlib
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("label", choices=("preflight-v2", "candidate-v1-first", "candidate-v1-retry", "candidate-v1-final",
                                          "reentry-control"))
    args = parser.parse_args()
    manifest = args.manifest.resolve(strict=True)
    raw = manifest.read_bytes()
    report = json.loads(raw)
    out = check.HERE/"check_evidence"/args.label
    if args.label == "reentry-control":
        if report["phase"] != "diagnostic-not-gate" or set(report["cases"]) != {"protect-file", "protect-memory"}:
            raise ValueError("expected only a paired old-product diagnostic observation")
        logs = {label: Path(check.pin.locked(row["baseline"]["log"])["path"])
                for label, row in report["cases"].items()}
        out.mkdir(parents=True, exist_ok=False)
        (out/"observation.json").write_bytes(raw)
        for label, path in logs.items():
            (out/(label+".log.gz")).write_bytes(gzip.compress(path.read_bytes(), mtime=0))
        return
    if report["status"] not in ("PASS", "FAIL"):
        raise ValueError("cannot archive an incomplete run")
    summary = {key: report[key] for key in ("phase", "status", "reference", "binary", "graph", "build", "locks")}
    summary["manifest"] = dict(path=str(manifest), sha256=hashlib.sha256(raw).hexdigest())
    summary["cases"] = {}
    with ExitStack() as stack:
        if report["phase"] == "preflight":
            for name in check.LOCKS:
                stream = stack.enter_context(Path("/tmp", name+".lock").open("a"))
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cli = Path(check.pin.locked(json.loads(check.REFERENCE.read_bytes())["cli"])["path"])
        for label, row in sorted(report["cases"].items()):
            entry = summary["cases"][label] = dict(fixture=row["fixture"], status=row["status"])
            for key in ("write_env", "error", "completed_pin_flushes", "prior_instances", "retry_pin_flushes",
                        "tables_after_fault", "schema_commits", "non_null_empty_port_count"):
                if key in row:
                    entry[key] = row[key]
            entry["exits"] = {key: [val["exit"], val["markers"]] for key, val in row.items()
                              if isinstance(val, dict) and "exit" in val}
            if report["phase"] == "preflight" and "write" in row and row["write"]["exit"] == 0:
                layout = check.inventory(cli, manifest.parent/label/"candidate.db")
                selected = set(row["write_env"]["EDADB_DUCKDB_NESTED_ROOT"].split(","))
                entry.update(actual_nested=sorted(layout["payloads"]), tables=len(layout["tables"]),
                             selected_collections_not_nested=sorted(selected.intersection(check.COLLECTIONS)-layout["payloads"].keys()))
            elif "catalog" in row:
                entry.update(actual_nested=sorted(row["catalog"]["payloads"]), tables=len(row["catalog"]["tables"]))
            if "counts_and_except_all" in row:
                entry["compared_relations"] = len(row["counts_and_except_all"])
            if "graph" in row:
                entry["graph"] = row["graph"].get("oracle")
    out.mkdir(parents=True, exist_ok=False)
    (out/"manifest.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    for label, row in report["cases"].items():
        if row["status"] == "FAIL":
            for step, receipt in row.items():
                if isinstance(receipt, dict) and "log" in receipt:
                    path = Path(check.pin.locked(receipt["log"])["path"])
                    (out/(label+"-"+step+".log.gz")).write_bytes(gzip.compress(path.read_bytes(), mtime=0))
    check.pin.save(out/"summary.json", summary)
    print(summary["status"], out)


if __name__ == "__main__":
    main()
