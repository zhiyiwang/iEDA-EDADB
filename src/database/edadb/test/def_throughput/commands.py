"""Fresh-file product comparison; stage and syscall diagnostics are separate processes."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[5]
PERF = ROOT / "scripts/edadb/performance"
BASE = PERF / "duckdb-filler/results/full-comparison/manifest.json"


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hashlib.sha256(handle.read()).hexdigest()


def main():
    baseline = json.loads(BASE.read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sync-trace", action="store_true")
    for engine in ("native", "sqlite", "duckdb"):
        parser.add_argument("--" + engine, default=baseline["binaries"][engine]["path"], type=Path)
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=False)
    workspace = ROOT / "scripts/design/sky130_gcd"
    source = workspace / "result/iPL_filler_result.def"
    script = PERF / "benchmark.tcl"
    binaries = {key: getattr(args, key).resolve() for key in ("native", "sqlite", "duckdb")}
    for key, path in binaries.items():
        if sha(path) != baseline["binaries"][key]["sha256"]:
            raise ValueError(f"Binary differs from milestone: {path}")
    if sha(source) != baseline["input_sha256"] or sha(script) != baseline["benchmark_sha256"]:
        raise ValueError("Input or Tcl driver differs from milestone")
    env = dict(os.environ, WORKSPACE=str(workspace), CONFIG_DIR=str(workspace / "iEDA_config"),
               FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"), TCL_SCRIPT_DIR=str(workspace / "script"),
               INPUT_DEF=str(source), NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null",
               EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")
    env.pop("LD_PRELOAD", None)
    with (work / "commands.tsv").open("x", buffering=1) as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["round", "engine", "pass", "phase", "ms", "process_peak_kib", "export_sha256"])

        def run(number, engine, mode, kind="formal"):
            name = f"{number}-{engine}-{mode}-{kind}"
            db = work / (f"{number}-{engine}.db" if mode == "read" or kind == "formal" else name + ".db")
            export = work / (name + ".def")
            if mode == "write" and db.exists():
                raise FileExistsError(db)
            (db if mode == "read" else source).read_bytes()
            settings = dict(env, PERF_MODE=mode, EDADB_DB_PATH=str(db), OUTPUT_DEF=str(export),
                            EDADB_STAGE_TIMING="1" if kind == "stages" else "0")
            cmd = ["taskset", "-c", "2", binaries[engine], "-script", script]
            if kind == "sync":
                cmd = ["strace", "-f", "-qq", "-yy", "-e", "trace=fsync,fdatasync",
                       "-o", work / (name + ".trace"), *cmd]
            rss = work / (name + ".rss")
            log = work / (name + ".log")
            with log.open("x") as out:
                subprocess.run(["/usr/bin/time", "-f", "%M", "-o", rss, *cmd], env=settings,
                               cwd=work, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=600)
            content = log.read_text(errors="replace")
            if engine == "duckdb" and content.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
                raise ValueError(name + ": unexpected threads")
            checksum = "" if mode == "write" else sha(export)
            if mode != "write" and checksum != baseline["canonical_sha256"]:
                raise ValueError(name + ": DEF differs from native")
            metrics = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$", content, re.M)
            expected = ["native_def_read", "native_def_write"] if mode == "native" else ["edadb_" + mode]
            if [key for key, _ in metrics] != expected:
                raise ValueError(name + ": missing command")
            peak = int(rss.read_text())
            for key, us in metrics:
                writer.writerow([number, engine, kind, key, int(us) / 1000, peak, checksum])
            if kind == "stages":
                details = dict(re.findall(r"^EDADB_DETAIL\t\w+\t([^\t]+)\tns\t(\d+)\t1$", content, re.M))
                keys = ["adapter.root.Net"] if mode == "read" else [
                    "schema.begin", "schema.tables", "schema.commit", "adapter.transaction.commit"]
                for key in keys:
                    writer.writerow([number, engine, kind, key, int(details[key]) / 1e6, peak, checksum])
            print(name, metrics, flush=True)

        for number in range(1 if args.sync_trace else 6):
            routes = ["native", "sqlite", "duckdb"]
            for engine in routes[number % 3:] + routes[:number % 3]:
                if args.sync_trace:
                    run(number, engine, "native" if engine == "native" else "write", "sync")
                elif engine == "native":
                    run(number, engine, "native")
                else:
                    run(number, engine, "write")
                    for kind in (["formal", "stages"] if number % 2 == 0 else ["stages", "formal"]):
                        run(number, engine, "read", kind)
                    if number == 0:
                        run(number, engine, "write", "stages")


if __name__ == "__main__":
    main()
