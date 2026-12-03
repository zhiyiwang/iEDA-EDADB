"""Compare full Sky130 reads/writes in fresh processes; timings are valid only after DEF verification."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024**2), b""):
            result.update(block)
    return result.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("native", "sqlite", "before", "after", "input", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--warmups", type=int, default=1)
    args = parser.parse_args()
    if args.rounds < 1 or args.warmups < 0:
        parser.error("Require >=1 measured round and >=0 warmups")
    project = Path(__file__).resolve().parents[5]
    driver = project / "scripts/edadb/performance/benchmark.tcl"
    design = project / "scripts/design/sky130_gcd"
    source = args.input.resolve(strict=True)
    engines = {name: getattr(args, name).resolve(strict=True) for name in ("native", "sqlite", "before", "after")}
    out = args.out.resolve()
    out.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) and key != "LD_PRELOAD"}
    env.update(WORKSPACE=str(design), CONFIG_DIR=str(design / "iEDA_config"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(design / "script"), TCL_SCRIPT_DIR=str(design / "script"),
               FOUNDRY_DIR=str(project / "scripts/foundry/sky130"), NETLIST_FILE="/dev/null",
               SPEF_FILE="/dev/null", SDC_FILE="/dev/null", INPUT_DEF=str(source),
               IEDA_EDADB_READ_MODE="ordered", EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="0")
    info = dict(host=platform.node(), cpu=args.cpu, rounds=args.rounds, warmups=args.warmups,
                input=str(source), bytes=source.stat().st_size, input_sha256=digest(source),
                driver_sha256=digest(driver), runner_sha256=digest(Path(__file__)),
                binaries={key: [str(binary), digest(binary)] for key, binary in engines.items()})
    (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
    with (out / "samples.tsv").open("x", buffering=1) as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("round", "route", "read_us", "write_us", "def_sha256"))
        for index in range(-args.warmups, args.rounds):
            shift = (index + args.warmups) % len(engines)
            routes = list(engines)
            samples = {}
            for route in routes[shift:] + routes[:shift]:
                stem = f"{index}-{route}"
                db, exported = out / (stem + ".db"), out / (stem + ".def")
                times = {}
                for phase in (("native",) if route == "native" else ("write", "read")):
                    digest(db if phase == "read" else source)
                    log = out / f"{stem}-{phase}.log"
                    with log.open("x") as output:
                        subprocess.run(["taskset", "-c", str(args.cpu), engines[route], "-script", driver],
                                       env=dict(env, PERF_MODE=phase, EDADB_DB_PATH=str(db), OUTPUT_DEF=str(exported)),
                                       cwd=out, stdout=output, stderr=subprocess.STDOUT, check=True)
                    content = log.read_text(errors="replace")
                    metrics = re.findall(r"^EDADB_PERF\t(\w+)\t(\d+)$", content, re.M)
                    expected = ["native_def_read", "native_def_write"] if phase == "native" else ["edadb_" + phase]
                    if [name for name, _ in metrics] != expected:
                        raise ValueError(f"Missing or unexpected metrics: {log}")
                    if route in ("before", "after") and "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1" not in content.splitlines():
                        raise ValueError(f"DuckDB threads not confirmed: {log}")
                    times.update({key.rsplit("_", 1)[1]: int(value) for key, value in metrics})
                samples[route] = (times["read"], times["write"], digest(exported))
            if any(sample[-1] != samples["native"][-1] for sample in samples.values()):
                raise ValueError(f"DEF roundtrip mismatch in round {index}; see {out}")
            for route, sample in samples.items():
                writer.writerow((index, route, *sample))
            print(f"verified round {index}: {samples['after'][:2]} us (read/write)", flush=True)


if __name__ == "__main__":
    main()
