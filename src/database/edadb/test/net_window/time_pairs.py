"""Serial DuckDB Tcl A/B: accepted Instance window vs final Net window.

    python3 time_pairs.py timing   # filler + routed_irt: one warmup, six measured pairs
    python3 time_pairs.py stages   # filler only: three independent diagnostic pairs

Requires a full PASS from net_window/check.py, not a control-only result.
The SQLite compatibility build is not a partner in these DuckDB pairs.
"""
import argparse
import fcntl
import os
from pathlib import Path
import socket
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as pairs
from net_window.build import ARCHIVES, FINAL_CORE, FINAL_WRITER, HISTORY, accepted, fresh, load, product_dir

GATE = Path("/tmp/net-window-check-v1/manifest.json")


def identity(args):
    control = accepted("duckdb")
    prior_path = HISTORY / "formal/manifest.json"
    prior = load(prior_path)
    before = pairs.fingerprint(product_dir("duckdb", reference=True) / "iEDA", control["binary_sha256"])
    build_path = args.candidate.parent / "build.json"
    build = load(build_path)
    after = pairs.fingerprint(args.candidate, build["binary_sha256"])
    if (prior["status"] != "PASS" or prior["binaries"]["candidate"] != before
            or build["engine"] != "duckdb" or build["reference_sha256"] != before["sha256"]
            or after["sha256"] == before["sha256"] or build["schema_sha256"] != control["schema_sha256"]
            or build["writer_sha256"] != FINAL_WRITER or set(build["commands"]) != ARCHIVES.keys()
            or any(build["snapshot"].get(name) != digest for name, digest in FINAL_CORE.items())):
        raise ValueError("Not the final Net-window rebuild against the accepted Instance-window control")
    gate = load(args.passed_check)
    if ((gate["phase"], gate["status"]) != ("check", "PASS")
            or gate["identity"]["control"] != before or gate["identity"]["candidate"] != after
            or gate["identity"]["candidate_build"] != pairs.fingerprint(build_path)):
        raise ValueError(f"Expected full acceptance for these binaries: {args.passed_check}")
    designs = pairs.DESIGNS if args.mode == "timing" else ("filler",)
    inputs = {}
    for design in designs:
        item = prior["inputs"][design]
        actual = pairs.fingerprint(pairs.WORK / "result" / pairs.DESIGNS[design], item["sha256"])
        verified = gate["identity"]["inputs"][design]
        if (pairs.fingerprint(Path(verified["path"]), verified["sha256"])["sha256"] != actual["sha256"]
                or gate["cases"][design]["native"]["sha256"] != item["native_export_sha256"]):
            raise ValueError(f"Input differs from the accepted design: {design}")
        inputs[design] = dict(actual, native_export_sha256=item["native_export_sha256"])
    drivers = [pairs.fingerprint(Path(row["path"]), row["sha256"]) for row in prior["drivers_and_lefs"]]
    cli = prior["duck_sql"]
    return dict(host=socket.gethostname(), cpu=args.cpu, mode=args.mode, duckdb_threads=1, read_mode="ordered",
                warmup_pairs_per_design=int(args.mode == "timing"),
                measured_pairs_per_design=6 if args.mode == "timing" else 3,
                ms_scope=prior["ms_scope"], rss_scope=prior["rss_scope"], inputs=inputs,
                nested_root_on_create="iNetSD", instance_window=128, binaries=dict(control=before, candidate=after),
                duck_sql=pairs.fingerprint(Path(cli["path"]), cli["sha256"]),
                drivers_and_lefs=drivers + [pairs.fingerprint(HERE / "time_pairs.py")],
                provenance=[pairs.fingerprint(path) for path in (prior_path, build_path, args.passed_check)])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("timing", "stages"))
    parser.add_argument("candidate", type=Path, nargs="?", default=product_dir("duckdb") / "iEDA")
    parser.add_argument("out", type=Path, nargs="?", help="new output directory under /tmp")
    parser.add_argument("--passed-check", type=Path, default=GATE)
    parser.add_argument("--cpu", type=int, default=2)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0):
        parser.error(f"CPU {args.cpu} is not available")
    args.candidate = args.candidate.resolve(strict=True)
    if not os.access(args.candidate, os.X_OK):
        parser.error(f"Candidate is not executable: {args.candidate}")
    batch = "formal" if args.mode == "timing" else "stages"
    with Path("/tmp/net-window-pairs.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another Net-window timing or stage run is still active")
        info = identity(args)
        out = fresh(args.out or Path(f"/tmp/net-window-{batch}-v2"))
        manifest = out / "manifest.json"
        pairs.save(manifest, dict(status="RUNNING", **info))
        try:
            summary = pairs.measure(args, info, out)
            if identity(args) != info:
                raise ValueError("Inputs changed during the run")
            pairs.save(out / "summary.json", summary)
            names = ["samples.tsv", "summary.json", "schema.json"]
            if args.mode == "stages":
                names.append("stages.tsv")
            outputs = {name: pairs.sha(out / name) for name in names}
        except (Exception, KeyboardInterrupt) as error:
            pairs.save(manifest, dict(status="FAILED", error=str(error), **info))
            raise
        pairs.save(manifest, dict(status="PASS", output_sha256=outputs, **info))


if __name__ == "__main__":
    main()
