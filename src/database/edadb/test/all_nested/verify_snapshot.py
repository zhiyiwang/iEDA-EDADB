"""Untimed release gate: reopen 16 Sky130 fixtures and compare DEF bytes and iDB backlinks."""
import argparse
import csv
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
WORKSPACE = ROOT / "scripts/design/sky130_gcd"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, folder, label, env, marker):
    log = folder / (label + ".log")
    with log.open("xb") as stream:
        subprocess.run(command, cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT,
                       timeout=300, check=True)
    lines = log.read_bytes().splitlines()
    if lines.count(marker) != 1:
        raise ValueError(f"Missing completion marker: {log}")
    return [line for line in lines if line.startswith((b"BACKLINK\t", b"VIRTUAL\t"))]


def verify_rollback(args, source_def, env, lefs):
    import check
    check.PROBE, args.cli = args.duckdb_rollback
    results = {}
    for txn in ("single", "split"):
        folder = args.out / ("rollback-" + txn)
        folder.mkdir()
        source = source_def
        if txn == "single":
            source = folder / "stress.def"
            check.pin.stress_source(args.out / "default_ipl/native.def", source)
        native = folder / "native.def"
        run([args.graph, "native", source, native, *lefs], folder, "native", env, b"GRAPH PASS")
        row = {}
        case = dict(source=check.pin.fingerprint(source), native_def=check.pin.fingerprint(native))
        check.rollback(args, folder, case, None, txn, row)
        results[txn] = dict(prior_instances=row["prior_instances"], flushed_pin_batches=row["completed_pin_flushes"],
                            tables_after_fault=row["tables_after_fault"], retry_def_sha256=row["retry_def"]["sha256"])
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "graph", "fixtures", "out"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=6)
    parser.add_argument("--duckdb-rollback", nargs=2, type=lambda value: Path(value).resolve(),
                        metavar=("FLUSH_PROBE", "SQL_CLI"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("EDADB_", "IEDA_", "PATHS_", "LD_PRELOAD"))}
    env.update(DESIGN_TCL_SCRIPT_DIR=str(WORKSPACE / "script"), FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"),
               SDC_FILE="/dev/null", EDADB_BENCH_DUCKDB_THREADS="1")
    script = 'source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl\nputs $TECH_LEF_PATH\nforeach f $LEF_PATH {puts $f}\n'
    lefs = subprocess.check_output(["tclsh"], input=script, text=True, env=env).splitlines()
    with (HERE.parent / "core_relational/results/20261130-7e35b3c1/cases/cases.tsv").open() as stream:
        fixtures = {row["case"]: (args.fixtures / (row["case"] + ".def"), row["input"], row["direct"])
                    for row in csv.DictReader(stream, delimiter="\t")}
    filler = "b2a8ade6f7e74f620491f56914a34d8fb89dd3efe957e4dc3ec4a42d50104c5e"
    fixtures["filler"] = (WORKSPACE / "result/iPL_filler_result.def", filler, filler)
    if len(fixtures) != 16:
        raise ValueError("Incomplete fixture inventory")

    def verify(name):
        source, input_hash, native_hash = fixtures[name]
        if sha(source) != input_hash:
            raise ValueError(f"Unexpected input: {source}")
        folder = args.out / name
        folder.mkdir()
        db = folder / "design.db"
        local = dict(env, INPUT_DEF=str(source), EDADB_DB_PATH=str(db), PB_MODE="write")
        run([args.binary, "-script", HERE.parent / "pin_batch/check.tcl"], folder, "write", local, b"PB_OK")
        reference = None
        for mode in ("native", "lookup", "ordered"):
            export = folder / (mode + ".def")
            trace = run([args.graph, "native" if mode == "native" else db, source, export, *lefs],
                        folder, mode, dict(local, IEDA_EDADB_READ_MODE=mode), b"GRAPH PASS")
            if mode == "native":
                reference = trace
            if not trace or reference != trace or sha(export) != native_hash:
                raise ValueError(f"Native DEF or object graph mismatch: {name}/{mode}")
        return name, dict(def_sha256=native_hash, graph_records=len(reference))

    with ThreadPoolExecutor(args.jobs) as pool:
        results = dict(pool.map(verify, sorted(fixtures)))
    receipt = dict(status="PASS", product_sha256=sha(args.binary), graph_sha256=sha(args.graph), cases=results)
    if args.duckdb_rollback:
        receipt["rollback"] = verify_rollback(args, fixtures["default_ipl"][0], env, lefs)
    (args.out / "audit.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(f"PASS: {len(results)} fixtures, independent reopen, Lookup/Ordered, DEF and graph")


if __name__ == "__main__":
    main()
