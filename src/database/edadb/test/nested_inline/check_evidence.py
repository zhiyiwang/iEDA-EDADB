"""Archive completed gate JSON, never database files or executables."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest",type=Path)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    raw = args.manifest.read_bytes()
    report = json.loads(raw)
    if report["status"] not in ("FAIL","PASS"):
        raise ValueError("Refusing unfinished manifest")
    result = {key:report[key] for key in ("status","control_sha256","candidate_sha256","session_threads","session_threads_setting")}
    result.update(manifest_sha256=hashlib.sha256(raw).hexdigest(),graph_sha256=report["graph_binary"]["sha256"],
                  check_sections={},rollback={},exits={})
    exits = {}
    for section in ("cases","extra","rollback","stress"):
        rows = report[section]
        result["check_sections"][section] = {name:row["status"] for name,row in sorted(rows.items())}
        for name,row in sorted(rows.items()):
            for label,receipt in row["processes"].items():
                role = "injected_after_flush" if label == "fault" else "graph" if "graph_ok" in receipt else "product"
                code = receipt["process_exit"]
                marker = receipt.get("tcl_ok",receipt.get("graph_ok"))
                exits.setdefault(role,Counter())[(code,marker)] += 1
            if section == "rollback" and row["status"] == "PASS":
                counts = row["reopened_rows"]
                result["rollback"][name] = dict(previous_instance_rows=row["prior_instance_rows"],
                    completed_pin_flushes=row["completed_pin_flushes"],writer_exit=row["processes"]["fault"]["process_exit"],
                    tcl_ok=row["processes"]["fault"]["tcl_ok"],reopened_tables=len(counts),reopened_rows=sum(counts.values()),
                    retry_pin_flushes=row["fresh_path_retry"]["pin_flushes"])
    result["exits"] = {role:[dict(process_exit=code,completion_markers=marker,count=count)
                             for (code,marker),count in sorted(hist.items())] for role,hist in exits.items()}
    args.out.mkdir(parents=True,exist_ok=False)
    (args.out/"manifest.json.gz").write_bytes(gzip.compress(raw,mtime=0))
    (args.out/"summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__ == "__main__":
    main()
