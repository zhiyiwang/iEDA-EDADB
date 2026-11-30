"""Paired full-command reads of one freshly written Sky130 filler database."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=["sqlite", "duckdb"])
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--all-roots", action="store_true",
                        help="validate the all-root adapter (no SpecialNet fallback)")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[4]
    binary, output = args.binary.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    workspace = root / "scripts/design/sky130_gcd"
    source = workspace / "result/iPL_filler_result.def"
    database = output / "design.db"
    script = root / "scripts/edadb/performance/benchmark.tcl"
    env = dict(os.environ, WORKSPACE=str(workspace), CONFIG_DIR=str(workspace / "iEDA_config"),
               FOUNDRY_DIR=str(root / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"), TCL_SCRIPT_DIR=str(workspace / "script"),
               INPUT_DEF=str(source), NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null",
               EDADB_DB_PATH=str(database), EDADB_STAGE_TIMING="0")
    for key in ("LD_PRELOAD", "EDADB_BENCH_DUCKDB_THREADS", "IEDA_EDADB_READ_MODE"):
        env.pop(key, None)
    if args.backend == "duckdb":
        env["EDADB_BENCH_DUCKDB_THREADS"] = "1"

    def run(phase, label, mode=None, diagnostic=False, fallback=False):
        settings = dict(env, PERF_MODE=phase, OUTPUT_DEF=str(output / (label + ".def")))
        settings["EDADB_STAGE_TIMING"] = str(int(diagnostic))
        if mode:
            settings["IEDA_EDADB_READ_MODE"] = mode
        with (output / (label + ".log")).open("w") as log:
            subprocess.run(["/usr/bin/time", "-f", "%M", "-o", str(output / (label + ".rss")),
                            "taskset", "-c", "2", str(binary), "-script", str(script)],
                           cwd=output, env=settings, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=900)
        content = (output / (label + ".log")).read_text(errors="replace")
        if ("SpecialNet: preserving insertion order with Lookup" in content) != fallback:
            raise ValueError(f"Unexpected SpecialNet reader: {label}")
        if args.backend == "duckdb" and phase != "native":
            if content.splitlines().count("EDADB_BENCH_CONFIG\tduckdb\tthreads\t1") != 1:
                raise ValueError(f"Unverified DuckDB thread setting: {label}")
        if phase != "native":
            value, = re.findall(r"^EDADB_PERF\tedadb_" + phase + r"\t(\d+)$", content, re.M)
            return int(value) / 1000

    run("native", "native")
    write_ms = run("write", "write")
    reference = sha(output / "native.def")
    with (output / "samples.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("round", "mode", "read_ms", "process_peak_kib"))
        for number in range(6):
            for mode in (("lookup", "ordered") if number % 2 == 0 else ("ordered", "lookup")):
                label = f"{number}-{mode}"
                database.read_bytes()
                elapsed = run("read", label, mode if number or mode == "ordered" else None)
                if sha(output / (label + ".def")) != reference:
                    raise ValueError(f"Canonical DEF mismatch: {label}")
                writer.writerow((number, mode, elapsed, (output / (label + ".rss")).read_text().strip()))
                stream.flush()
                print(label, elapsed, flush=True)
    stages = {}
    for mode in ("lookup", "ordered"):
        label = "diagnostic-" + mode
        run("read", label, mode, diagnostic=True)
        if sha(output / (label + ".def")) != reference:
            raise ValueError(f"Canonical DEF mismatch: {label}")
        content = (output / (label + ".log")).read_text()
        stages[mode] = {}
        families = ("Design", "Die", "Row", "TrackGrid", "GCellGrid", "Via", "Region", "Instance",
                    "Pin", "Blockage", "Slot", "Group", "Fill", "SpecialNet", "Net") if args.all_roots else (
                    "TrackGrid", "SpecialNet", "Net")
        for family in families:
            value, = re.findall(r"^EDADB_DETAIL\tread\tadapter\.root\." + family + r"\tns\t(\d+)\t1$", content, re.M)
            stages[mode][family] = int(value) / 1000000
    original = source.read_text()
    block = re.search(r"^SPECIALNETS 2 ;\n(.*?)^END SPECIALNETS", original, re.M | re.S)
    if not block:
        raise ValueError("Expected the two SpecialNets of the Sky130 filler fixture")
    first, second = re.split(r"(?=^- )", block[1], flags=re.M)[1:]
    reversed_input = output / "reversed-input.def"
    reversed_input.write_text(original[:block.start(1)] + second + first + original[block.end(1):])
    env.update(INPUT_DEF=str(reversed_input), EDADB_DB_PATH=str(output / "reversed.db"))
    run("native", "reversed-native")
    run("write", "reversed-write")
    run("read", "reversed-ordered", "ordered", fallback=not args.all_roots)
    if sha(output / "reversed-native.def") != sha(output / "reversed-ordered.def"):
        raise ValueError("Reversed SpecialNet order was not preserved")
    if args.all_roots:
        aux = output / "aux.def"
        subprocess.run(["bash", "-c", 'source "$1"; generate_aux_optional_fixture "$BASE_DEF" "$2"',
                        "fixture", root / "src/database/edadb/test/run_idb_roundtrip_regression.sh", aux], check=True)
        env.update(INPUT_DEF=str(aux), EDADB_DB_PATH=str(output / "aux.db"))
        run("native", "aux-native")
        run("write", "aux-write")
        for mode in ("lookup", "ordered"):
            run("read", "aux-" + mode, mode)
            if sha(output / "aux-native.def") != sha(output / ("aux-" + mode + ".def")):
                raise ValueError(f"Optional DEF sections mismatch: {mode}")
    (output / "audit.json").write_text(json.dumps(dict(
        status="PASS", backend=args.backend, core=subprocess.check_output(["git", "rev-parse", "HEAD"],
        cwd=root / "src/database/edadb/core", text=True).strip(), binary_sha256=sha(binary),
        parent_base=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        adapter_sha256=sha(root / "src/database/manager/builder/def_builder/def_read_edadb.cpp"),
        benchmark_sha256=sha(script), runner_sha256=sha(Path(__file__)),
        canonical_sha256=reference, input_sha256=sha(source), cpu=2, warmup_pairs=1,
        formal_pairs=5, diagnostic_root_ms=stages, write_setup_ms=write_ms,
        reader_scope="all roots" if args.all_roots else "TrackGrid and SpecialNet",
        optional_sections_roundtrip="PASS" if args.all_roots else "not tested",
        reversed_special_net_order="PASS"), indent=2) + "\n")


if __name__ == "__main__":
    main()
