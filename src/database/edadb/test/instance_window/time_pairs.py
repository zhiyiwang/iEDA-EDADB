"""Same-host whole-command A/B. Run timing and stages separately, with fresh output directories.

    python3 time_pairs.py timing /path/to/candidate/iEDA /tmp/instance-timing
    python3 time_pairs.py stages /path/to/candidate/iEDA /tmp/instance-stages

A = accepted nested-Net, per-Instance control; B = its Instance-window relink.
Times cover synchronous Tcl edadb_write/read only. RSS covers the entire fresh process,
including LEF loading and untimed DEF import/export. Historical four-way measurements
are an independent batch, never partners in this comparison.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import socket
import statistics
import subprocess
from contextlib import ExitStack
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HISTORY = HERE.parent / "core_nested/results"
WORK = ROOT / "scripts/design/sky130_gcd"
TCL = ROOT / "scripts/edadb/performance/benchmark.tcl"
CONTROL = Path("/tmp/ieda-core-nested-v2/iEDA")
ROUTES = ("control", "candidate")
DESIGNS = {"filler": "iPL_filler_result.def", "routed_irt": "iRT_result.def"}
COMMANDS = ("write", "read")
REQUIRED = {"write": {"schema.begin", "schema.commit", "adapter.transaction.begin", "adapter.transaction.commit"},
            "read": set()}


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(path, expected=None):
    digest = sha(path)
    if expected is not None and expected != digest:
        raise ValueError(f"{path}: SHA256 {digest}, expected {expected}")
    return {"path": str(path), "sha256": digest}


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def identity(args, designs):
    check_path = HISTORY / "check/manifest.json"
    check = json.loads(check_path.read_text())
    if (check["phase"], check["status"]) != ("check", "PASS"):
        raise ValueError("Expected the accepted nested-Net check manifest")
    accepted = check["identity"]
    control = fingerprint(CONTROL, accepted["binaries"]["nested"]["sha256"])
    candidate = fingerprint(args.candidate)
    if control["sha256"] == candidate["sha256"]:
        raise ValueError("Candidate is the unchanged control")
    base_build = HISTORY / "build.json"
    base = json.loads(base_build.read_text())
    build_path = args.candidate_build or args.candidate.parent / "build.json"
    build = json.loads(build_path.read_text())
    if (base["binary_sha256"] != control["sha256"] or build["engine"] != "duckdb"
            or build["binary_sha256"] != candidate["sha256"] or build["reference_sha256"] != control["sha256"]
            or build["schema_sha256"] != base["idb_schema_sha256"]
            or build["reference_archive_sha256"] != base["private_archives"]["libdef_builder.a"]):
        raise ValueError(f"Candidate build is not the writer-only relink of the accepted control: {build_path}")
    inputs = {}
    for design in designs:
        native = check["result"][design]["graph"]["native"]["export"]
        if native != check["result"][design]["strict"]["nested"]:
            raise ValueError(f"Unverified native oracle for {design}")
        inputs[design] = dict(fingerprint(WORK / "result" / DESIGNS[design], accepted["inputs"][design]),
                              native_export_sha256=native)
    drivers = [fingerprint(Path(path), digest) for path, digest in accepted["code_and_lefs"].items()
               if Path(path).suffix in (".tcl", ".lef", ".tlef")]
    if str(TCL) not in {item["path"] for item in drivers}:
        raise ValueError("Benchmark Tcl not covered by accepted driver hashes")
    cli = accepted["binaries"]["duck_sql"]
    return dict(host=socket.gethostname(), cpu=args.cpu, mode=args.mode, duckdb_threads=1, read_mode="ordered",
                warmup_pairs_per_design=1 if args.mode == "timing" else 0,
                measured_pairs_per_design=6 if args.mode == "timing" else 3,
                ms_scope="Synchronous Tcl command only", rss_scope="Whole iEDA process peak KiB",
                nested_root_on_create="iNetSD", writer="core Appender", inputs=inputs,
                binaries=dict(control=control, candidate=candidate), duck_sql=fingerprint(Path(cli["path"]), cli["sha256"]),
                drivers_and_lefs=drivers + [fingerprint(Path(__file__).resolve())],
                provenance=[fingerprint(path) for path in (check_path, base_build, build_path)],
                candidate_writer_sha256=build["writer_sha256"],
                historical_four_way="Independent batch; no historical samples enter these pairs.")


def environment():
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IEDA_", "EDADB_", "NET_WRITE_", "PATHS_", "LD_"))}
    return dict(env, WORKSPACE=str(WORK), CONFIG_DIR=str(WORK / "iEDA_config"),
                DESIGN_TCL_SCRIPT_DIR=str(WORK / "script"), TCL_SCRIPT_DIR=str(WORK / "script"),
                FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
                NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null",
                EDADB_BENCH_DUCKDB_THREADS="1", IEDA_EDADB_READ_MODE="ordered")


def parse(log, command, diagnostic):
    lines = log.read_text(errors="replace").splitlines()
    config = [line for line in lines if line.startswith("EDADB_BENCH_CONFIG")]
    metrics = [line for line in lines if line.startswith("EDADB_PERF")]
    match = re.fullmatch(rf"EDADB_PERF\tedadb_{command}\t([0-9]+)", metrics[0]) if len(metrics) == 1 else None
    if config != ["EDADB_BENCH_CONFIG\tduckdb\tthreads\t1"] or not match or int(match[1]) <= 0:
        raise ValueError(f"Missing/invalid DuckDB configuration or command time: {log}")
    timers = {}
    for line in lines:
        if not line.startswith(("EDADB_STAGE", "EDADB_DETAIL")):
            continue
        timer = re.fullmatch(rf"EDADB_(STAGE|DETAIL)\t{command}\t([^\t]+)\tns\t([0-9]+)(?:\t([0-9]+))?", line)
        if not diagnostic or not timer:
            raise ValueError(f"Unexpected timer in {log}: {line}")
        kind, name, ns, calls = timer.groups()
        if (kind, name) in timers or (kind == "DETAIL") != (calls is not None):
            raise ValueError(f"Duplicate or malformed timer in {log}: {line}")
        timers[kind, name] = (int(ns), int(calls) if calls is not None else None)
    if diagnostic:
        stages = {name: value for (kind, name), (value, _) in timers.items() if kind == "STAGE"}
        if (stages.keys() != {"init", "create", command, "other", "command"}
                or stages["command"] != sum(stages.values()) - stages["command"]):
            raise ValueError(f"Incomplete stage accounting: {log}")
        for name in REQUIRED[command] | {"adapter.root.Instance", "adapter.root.Net"}:
            if timers.get(("DETAIL", name), (None, None))[1] != 1:
                raise ValueError(f"Expected exactly one {name} in {log}")
    return int(match[1]) / 1000, timers


def run_command(out, db, source, binary, cpu, command, diagnostic):
    prefix = out / f"{db.stem}-{command}"
    log, rss, export = (prefix.with_suffix(ext) for ext in (".log", ".rss", ".def"))
    env = dict(environment(), INPUT_DEF=source["path"], PERF_MODE=command, EDADB_DB_PATH=str(db),
               OUTPUT_DEF=str(export), EDADB_STAGE_TIMING="1" if diagnostic else "0")
    if command == "write":
        if db.exists():
            raise FileExistsError(db)
        env["EDADB_DUCKDB_NESTED_ROOT"] = "iNetSD"
    (db if command == "read" else Path(source["path"])).read_bytes()
    argv = ["taskset", "-c", str(cpu), "/usr/bin/time", "-f", "%M", "-o", rss, binary, "-script", TCL]
    with log.open("x") as stream:
        subprocess.run(argv, cwd=out, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=600)
    ms, timers = parse(log, command, diagnostic)
    peak = int(rss.read_text())
    if peak <= 0 or db.stat().st_size <= 0:
        raise ValueError(f"Missing peak RSS or database: {log}")
    digest = fingerprint(export, source["native_export_sha256"])["sha256"] if command == "read" else ""
    return ms, peak, digest, timers


def schema(db, cli, cpu):
    literal = str(db).replace("'", "''")
    sql = (f"SET threads=1; ATTACH '{literal}' AS stored (READ_ONLY); "
           "SELECT to_json([kind,name,sql]) FROM ("
           "SELECT 'table' kind,table_name AS name,sql FROM duckdb_tables() "
           "WHERE database_name='stored' AND schema_name='main' UNION ALL "
           "SELECT 'index',index_name,sql FROM duckdb_indexes() WHERE database_name='stored' AND schema_name='main'"
           ") ddl ORDER BY kind,name")
    lines = subprocess.check_output(["taskset", "-c", str(cpu), cli, ":memory:", sql], text=True,
                                    env=environment(), timeout=60).splitlines()
    rows = [json.loads(line) for line in lines]
    tables = {name: ddl for kind, name, ddl in rows if kind == "table"}
    if len(tables) != 34 or "__edadb_children_v1" not in tables.get("iNetSD", "") or "iInstSD" not in tables:
        raise ValueError(f"Not the accepted nested-Net / relational-Instance layout: {db}")
    return rows


def order(pair, design):
    return ROUTES if (pair % 2 == 1) == (design == "filler") else ROUTES[::-1]


def paired(series):
    before, after = ([series[pair][route] for pair in sorted(series)] for route in ROUTES)
    diffs = [left - right for left, right in zip(before, after)]
    result = dict(pairs=sorted(series), median=dict(control=statistics.median(before), candidate=statistics.median(after)),
                  median_control_minus_candidate=statistics.median(diffs), candidate_lower=sum(delta > 0 for delta in diffs))
    if min(after) > 0:
        ratios = [left / right for left, right in zip(before, after)]
        result.update(control_over_candidate=ratios, median_paired_ratio=statistics.median(ratios))
    return result


def measure(args, info, out):
    diagnostic = args.mode == "stages"
    pairs = range(1, 4) if diagnostic else range(7)
    databases = []
    summary = {}
    with ExitStack() as stack:
        def table(name, header):
            stream = stack.enter_context((out / name).open("x", newline="", buffering=1))
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(header)
            return writer

        keys = ["design", "pair", "sample", "position", "route", "command"]
        samples = table("samples.tsv", keys + ["ms", "process_peak_rss_kib", "db_bytes", "export_sha256"])
        details = table("stages.tsv", keys + ["kind", "stage", "ns", "ms", "calls"]) if diagnostic else None
        for design, source in info["inputs"].items():
            series = {}
            for pair in pairs:
                sample = "diagnostic" if diagnostic else ("formal" if pair else "warmup")
                for position, route in enumerate(order(pair, design), 1):
                    db = out / f"{design}-{pair}-{route}.db"
                    databases.append(db)
                    for command in COMMANDS:
                        ms, peak, digest, timers = run_command(out, db, source, info["binaries"][route]["path"],
                                                               args.cpu, command, diagnostic)
                        key = [design, pair, sample, position, route, command]
                        samples.writerow(key + [ms, peak, db.stat().st_size, digest])
                        values = {"ms": ms, "process_peak_rss_kib": peak}
                        for (kind, name), (ns, calls) in timers.items():
                            details.writerow(key + [kind, name, ns, ns / 1e6, calls])
                            values[f"{kind}.{name}.ms"] = ns / 1e6
                        if pair:
                            for metric, value in values.items():
                                series.setdefault((command, metric), {}).setdefault(pair, {})[route] = value
                print(f"{args.mode} {design} {sample} {pair}: strict DEF PASS", flush=True)
            summary[design] = {command: {} for command in COMMANDS}
            for (command, metric), values in series.items():
                if set(values) != set(pairs) - {0} or any(row.keys() != set(ROUTES) for row in values.values()):
                    raise ValueError(f"Incomplete pairs: {design} {command} {metric}")
                summary[design][command][metric] = paired(values)
    reference = next(db for db in databases if db.stem.endswith("-control"))
    expected = schema(reference, info["duck_sql"]["path"], args.cpu)
    save(out / "schema.json", expected)
    for db in databases:
        if db != reference and schema(db, info["duck_sql"]["path"], args.cpu) != expected:
            raise ValueError(f"Physical schema differs from {reference}: {db}")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("timing", "stages"))
    parser.add_argument("candidate", type=Path, help="Instance-window DuckDB iEDA executable")
    parser.add_argument("out", type=Path, help="new output directory; existing paths are refused")
    parser.add_argument("--cpu", type=int, default=2)
    parser.add_argument("--candidate-build", type=Path, help="writer-only build manifest (default: beside candidate)")
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0):
        parser.error(f"CPU {args.cpu} is not available")
    args.candidate = args.candidate.resolve(strict=True)
    if not args.candidate.is_file() or not os.access(args.candidate, os.X_OK):
        parser.error(f"Candidate is not executable: {args.candidate}")
    out = args.out.resolve()
    designs = DESIGNS if args.mode == "timing" else ("filler",)
    info = identity(args, designs)
    out.mkdir(parents=True, exist_ok=False)
    manifest = out / "manifest.json"
    save(manifest, dict(status="RUNNING", **info))
    try:
        summary = measure(args, info, out)
        if identity(args, designs) != info:
            raise ValueError("Fingerprints changed during the run")
        save(out / "summary.json", summary)
        files = ["samples.tsv", "summary.json", "schema.json"]
        if args.mode == "stages":
            files.append("stages.tsv")
        outputs = {name: sha(out / name) for name in files}
    except (Exception, KeyboardInterrupt) as error:
        save(manifest, dict(status="FAILED", error=str(error), **info))
        raise
    save(manifest, dict(status="PASS", output_sha256=outputs, **info))


if __name__ == "__main__":
    main()
