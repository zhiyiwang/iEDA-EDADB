"""Repeat the accepted Net-window Tcl measurement, changing only the two binaries."""
import argparse
import fcntl
from pathlib import Path
import socket
from build import HERE, PRIOR, base, control
from instance_window import time_pairs as pairs


def identity(args):
    previous, record = control("duckdb")
    gate_path = Path("/tmp/pin-batch-check-v1/manifest.json")
    gate = base.load(gate_path)
    candidate = Path("/tmp/pin-batch-duck-v1/iEDA")
    build = candidate.parent/"build.json"
    after = base.load(build)
    before = pairs.fingerprint(previous/"iEDA", record["binary_sha256"])
    current = pairs.fingerprint(candidate, after["binary_sha256"])
    if (gate["status"] != "PASS" or gate["control_sha256"] != before["sha256"]
            or gate["candidate_sha256"] != current["sha256"] or current["sha256"] == before["sha256"]
            or after["reference_sha256"] != before["sha256"] or after["schema_sha256"] != record["schema_sha256"]):
        raise ValueError("Build or correctness gate does not match the A/B products")
    template = base.load(PRIOR/"formal/manifest.json")
    assert template["status"] == "PASS" and template["binaries"]["candidate"] == before
    assert socket.gethostname() == template["host"]
    inputs = {key: row for key, row in template["inputs"].items() if args.mode == "timing" or key == "filler"}
    for row in list(inputs.values()) + template["drivers_and_lefs"] + [template["duck_sql"]]:
        pairs.fingerprint(Path(row["path"]), row["sha256"])
    return dict(host=template["host"], cpu=args.cpu, mode=args.mode, inputs=inputs,
                binaries=dict(control=before, candidate=current), duck_sql=template["duck_sql"],
                parent=record["parent"], core=record["core"], nested_root="iNetSD", read_mode="ordered",
                duckdb_threads=1, schema_sha256=record["schema_sha256"], drivers_and_lefs=template["drivers_and_lefs"],
                gate=pairs.fingerprint(gate_path), build=pairs.fingerprint(build),
                runner=pairs.fingerprint(HERE/"pairs.py"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("timing","stages"))
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.cpu = 2
    with Path("/tmp/pin-batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = identity(args)
        out = base.fresh(args.out)
        manifest = out/"manifest.json"
        pairs.save(manifest,dict(status="RUNNING", **info))
        try:
            pairs.save(out/"summary.json", pairs.measure(args, info, out))
            assert info == identity(args)
        except BaseException:
            pairs.save(manifest,dict(status="FAILED", **info))
            raise
        files = ["samples.tsv","schema.json","summary.json"] + (["stages.tsv"] if args.mode=="stages" else [])
        pairs.save(manifest,dict(status="PASS", hashes={name:base.sha(out/name) for name in files}, **info))
