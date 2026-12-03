"""Single-design Appender scale sweep; one process at a time, publish verified samples incrementally."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

from compare_family import digest


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path, help="Directory holding gcd-{100mb,1gb}.{def,json}")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sizes", choices=("100mb", "1gb"), nargs="+", default=["100mb", "1gb"])
    parser.add_argument("--resume", action="store_true", help="Keep verified samples in this run; do not overwrite trial directories")
    args = parser.parse_args()
    work = args.out.resolve()
    work.mkdir(exist_ok=args.resume)
    here = Path(__file__).resolve().parent
    evidence = here / "results/family-batch"
    project = here.parents[4]
    driver = project / "scripts/edadb/performance/benchmark.tcl"
    design = project / "scripts/design/sky130_gcd"
    prior = json.loads((evidence / "10mb.json").read_text())
    if os.uname().nodename != prior["host"] or digest(driver) != prior["driver_sha256"]:
        raise ValueError("Host/driver differs from the 10 MB benchmark")
    for binary, expected in prior["binaries"].values():
        if digest(Path(binary)) != expected:
            raise ValueError(f"Binary mismatch: {binary}")
    sizes = tuple(dict.fromkeys(args.sizes))
    sources = {size: (args.inputs / f"gcd-{size}.def").resolve(strict=True) for size in sizes}
    fixtures = {size: json.loads(source.with_suffix(".json").read_text()) for size, source in sources.items()}
    for size, source in sources.items():
        if fixtures[size]["sha256"] != digest(source) or fixtures[size]["bytes"] != source.stat().st_size:
            raise ValueError(f"Invalid {size} input")
    env = {key: val for key, val in os.environ.items() if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) and key != "LD_PRELOAD"}
    env.update(WORKSPACE=str(design), CONFIG_DIR=str(design / "iEDA_config"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(design / "script"), TCL_SCRIPT_DIR=str(design / "script"),
               FOUNDRY_DIR=str(project / "scripts/foundry/sky130"), NETLIST_FILE="/dev/null",
               SDC_FILE="/dev/null", SPEF_FILE="/dev/null", IEDA_EDADB_READ_MODE="ordered",
               EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="0")
    schedule = [(size, route) for size, routes in (("100mb", ("native", "after", "sqlite")),
                ("1gb", ("native", "after", "sqlite")), ("100mb", ("before",)), ("1gb", ("before",))) if size in sizes for route in routes]
    manifest = dict(host=prior["host"], cpu=prior["cpu"], duckdb_threads=1, rounds=1, warmups=0,
                    inputs=fixtures, driver_sha256=digest(driver), runner_sha256=digest(Path(__file__)),
                    binaries=prior["binaries"], schedule=schedule)
    golden = {}
    finished = set()
    if args.resume:
        original = json.loads((work / "manifest.json").read_text())
        if any(original[key] != manifest[key] for key in ("driver_sha256", "host", "cpu", "binaries")) or any(
                original["inputs"][size] != fixtures[size] for size in sizes):
            raise ValueError("Resume identity differs from original run")
        with (work / "samples.tsv").open() as samples:
            for row in csv.DictReader(samples, delimiter="\t"):
                if row["size"] in sizes:
                    if row["route"] == "native":
                        golden[row["size"]] = row["def_sha256"]
                    if row["def_sha256"] != golden[row["size"]]:
                        raise ValueError("Invalid existing sample")
                    finished.add((row["size"], row["route"]))
    (work / ("resume.json" if args.resume else "manifest.json")).write_text(json.dumps(manifest, indent=2) + "\n")
    with (work / "samples.tsv").open("a" if args.resume else "x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        if not args.resume:
            writer.writerow(("size", "route", "bytes", "read_us", "write_us", "def_sha256"))
        for size, route in schedule:
            if (size, route) in finished:
                continue
            if route != "native" and size not in golden:
                print("SKIP", size, route, "no verified native baseline", flush=True)
                continue
            folder = work / f"{size}-{route}"
            folder.mkdir()
            db, export = folder / "design.db", folder / "export.def"
            metrics = {}
            try:
                for phase in (("native",) if route == "native" else ("write", "read")):
                    if shutil.disk_usage(work).free < max(8 * 1024**3, 16 * sources[size].stat().st_size):
                        raise RuntimeError("Insufficient free disk space")
                    digest(db if phase == "read" else sources[size])
                    log = folder / f"{phase}.log"
                    print("START", size, route, phase, time.strftime("%F %T"), flush=True)
                    with log.open("x") as output:
                        proc = subprocess.Popen(["taskset", "-c", str(prior["cpu"]), prior["binaries"][route][0], "-script", driver],
                                                env=dict(env, INPUT_DEF=str(sources[size]), EDADB_DB_PATH=str(db),
                                                         OUTPUT_DEF=str(export), PERF_MODE=phase),
                                                cwd=folder, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
                        try:
                            while proc.poll() is None:
                                memory = Path("/proc/meminfo").read_text()
                                if int(re.search(r"^MemAvailable:\s+(\d+)", memory, re.M)[1]) < 12 * 1024**2:
                                    raise RuntimeError("Memory reserve below 12 GiB")
                                try:
                                    status = Path(f"/proc/{proc.pid}/status").read_text()
                                except FileNotFoundError:
                                    continue
                                swapped = re.search(r"^VmSwap:\s+(\d+)", status, re.M)
                                if swapped and int(swapped[1]) > 0:
                                    raise RuntimeError("Benchmark process started swapping")
                                time.sleep(2)
                        finally:
                            if proc.poll() is None:
                                os.killpg(proc.pid, signal.SIGKILL)
                                proc.wait()
                        if proc.returncode:
                            raise RuntimeError(f"iEDA exit {proc.returncode}: {log}")
                    content = log.read_text(errors="replace")
                    records = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$", content, re.M)
                    expected = ["native_def_read", "native_def_write"] if phase == "native" else ["edadb_" + phase]
                    if [key for key, _ in records] != expected:
                        raise ValueError(f"Incomplete timing: {log}")
                    if route in ("before", "after") and "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1" not in content.splitlines():
                        raise ValueError(f"Wrong DuckDB configuration: {log}")
                    metrics.update((key.rsplit("_", 1)[1], int(value)) for key, value in records)
                fingerprint = digest(export)
                if route == "native":
                    golden[size] = fingerprint
                if fingerprint != golden[size]:
                    raise ValueError("DEF differs from same-run native export")
                writer.writerow((size, route, fixtures[size]["bytes"], metrics["read"], metrics["write"], fingerprint))
                print("VERIFIED", size, route, metrics, flush=True)
            except Exception as error:
                print("FAILED", size, route, repr(error), flush=True)
                (folder / "error.txt").write_text(repr(error) + "\n")
    print("END", time.strftime("%F %T"), flush=True)


if __name__ == "__main__":
    run()
