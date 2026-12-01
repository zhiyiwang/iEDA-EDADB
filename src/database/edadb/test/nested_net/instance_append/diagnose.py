"""Out-of-band Instance stage, traced INSERT counts and optional-field regression."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import re
import subprocess
import sys

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[1] / "def_throughput"))
from commands import BASE, PERF, ROOT, sha

parser = argparse.ArgumentParser()
for name in ("candidate", "probe", "cli", "out"):
    parser.add_argument(name, type=Path)
parser.add_argument("--checks-only", action="store_true")
args = parser.parse_args()
binary, probe, cli, out = (path.resolve() for path in (args.candidate, args.probe, args.cli, args.out))
out.mkdir()
baseline = json.loads(BASE.read_text())
native = Path(baseline["binaries"]["native"]["path"])
driver = PERF / "benchmark.tcl"
workspace = ROOT / "scripts/design/sky130_gcd"
filler = workspace / "result/iPL_filler_result.def"
assert sha(native) == baseline["binaries"]["native"]["sha256"]
assert sha(filler) == baseline["input_sha256"] and sha(driver) == baseline["benchmark_sha256"]
edge = out / "optional.def"
original = filler.read_text()
modified, count = re.subn(r"(^    - ctrl/_34_ [^\n]*\n)(      ;$)",
                          r"\1      + WEIGHT 13\n      + HALO SOFT 10 20 30 40\n      + ROUTEHALO 100 met1 met3\n\2",
                          original, flags=re.M)
assert count == 1
edge.write_text(modified)

def run(label, enabled, mode="write", source=filler, reject_duplicate=False, cpu=2, **extra):
    env = dict(os.environ, WORKSPACE=str(workspace), CONFIG_DIR=str(workspace / "iEDA_config"),
               FOUNDRY_DIR=str(ROOT / "scripts/foundry/sky130"), DESIGN_TOP="gcd",
               DESIGN_TCL_SCRIPT_DIR=str(workspace / "script"), TCL_SCRIPT_DIR=str(workspace / "script"),
               NETLIST_FILE="/dev/null", SDC_FILE="/dev/null", SPEF_FILE="/dev/null", INPUT_DEF=str(source),
               PERF_MODE=mode, EDADB_DB_PATH=str(out / (label + ".db")), OUTPUT_DEF=str(out / (label + ".def")),
               IEDA_EDADB_READ_MODE="ordered", EDADB_BENCH_DUCKDB_THREADS="1",
               IEDA_DUCKDB_INSTANCE_APPENDER=str(enabled), EDADB_STAGE_TIMING="0")
    for name in ("LD_PRELOAD", "NET_WRITE_FAIL_AFTER_APPEND", "NET_WRITE_STAGES"):
        env.pop(name, None)
    env.update(extra)
    with (out / f"{label}-{mode}.log").open("x") as handle:
        result = subprocess.run(["/usr/bin/time", "-o", out / f"{label}-{mode}.rss", "-f", "%M",
                                 "taskset", "-c", str(cpu), native if mode=="native" else binary, "-script", driver],
                                env=env, cwd=out, stdout=handle, stderr=subprocess.STDOUT, timeout=180)
    log = (out / f"{label}-{mode}.log").read_text()
    if reject_duplicate:
        assert result.returncode != 0 and "duplicate key" in log.lower() and "EDADB_PERF\tedadb_write" not in log
        return log
    result.check_returncode()
    if mode != "native":
        assert f"EDADB_PERF\tedadb_{mode}\t" in log and "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1" in log
    return log

def record_stages(stream):
    table = csv.writer(stream, delimiter="\t", lineterminator="\n")
    table.writerow(("round", "appender", "phase", "ms"))
    for index in range(4):
        for enabled in ((0, 1) if index % 2 else (1, 0)):
            log = run(f"stage-{index}-{enabled}", enabled, EDADB_STAGE_TIMING="1")
            for name in ("Instance", "SpecialNet", "Pin", "Net"):
                matches = re.findall(rf"^EDADB_DETAIL\twrite\tadapter\.root\.{name}\tns\t(\d+)\t1$", log, re.M)
                assert len(matches) == 1
                table.writerow((index, enabled, name, int(matches[0])/1e6))
            for name, pattern in {
                "init": r"^EDADB_STAGE\twrite\tinit\tns\t(\d+)$",
                "create": r"^EDADB_STAGE\twrite\tcreate\tns\t(\d+)$",
                "data_commit": r"^EDADB_DETAIL\twrite\tadapter\.transaction\.commit\tns\t(\d+)\t1$"
            }.items():
                matches = re.findall(pattern, log, re.M)
                assert len(matches) == 1
                table.writerow((index, enabled, name, int(matches[0])/1e6))
        print(f"stage diagnostic {index}/3", flush=True)

audit = {"binary_sha256":sha(binary), "probe_sha256":sha(probe), "edge_input_sha256":sha(edge)}
if not args.checks_only:
    with (out / "stages.tsv").open("x", buffering=1) as stream:
        record_stages(stream)
    audit["process_peak_kib_including_input_and_lef"] = {
        str(enabled):[int((out / f"stage-{index}-{enabled}-write.rss").read_text()) for index in (1,2,3)]
        for enabled in (0,1)
    }
def check_probe(enabled):
    log = run(f"probe-{enabled}", enabled, cpu=4+enabled, LD_PRELOAD=str(probe))
    counts = Counter((name.strip('"'), kind) for kind,name in
                     re.findall(r"^INSERT_PROBE\t(\w+)\t([^\n]+)$", log, re.M))
    assert sum(counts[name,"execute"] for name in {key[0] for key in counts} if name.startswith("iSpecNetSD")) == 1346
    actual = [counts["iInstSD",kind] for kind in ("execute", "rebind")]
    assert actual == ([2604, 2604] if not enabled else [0, 0])
    audit[f"instance_execute_rebind_{enabled}"] = actual

def query(db, sql):
    return subprocess.check_output([cli, out / (db + ".db"), sql], text=True).strip()

def check_optional(enabled):
    label = f"edge-{enabled}"
    run(label, enabled, source=edge, cpu=6+enabled)
    run(label, enabled, "read", edge, cpu=6+enabled)
    actual = query(label, """SELECT count(*) FROM iInstSD WHERE _name_sd='ctrl/_34_'
        AND _weight_sd=13 AND _halo_sd__is_soft
        AND (_halo_sd__extend_left,_halo_sd__extend_bottom,_halo_sd__extend_right,_halo_sd__extend_top)=(10,20,30,40)
        AND (_route_halo_sd__route_distance_sd,_route_halo_sd__layer_bottom_name_sd,_route_halo_sd__layer_top_name_sd)
          =(100,'met1','met3')""")
    assert actual == "1"
first = re.search(r"^COMPONENTS 2604 ;\n(\s*- .*?;)", original, re.M | re.S)
assert first and original.count("END COMPONENTS") == 1
bad = out / "duplicate-input.def"
bad.write_text(original.replace("COMPONENTS 2604 ;", "COMPONENTS 2605 ;").replace(
    "END COMPONENTS", first[1] + "\nEND COMPONENTS"))
def check_duplicate(enabled):
    label = f"duplicate-{enabled}"
    run(label, enabled, source=bad, reject_duplicate=True, cpu=8+enabled)
    tables = query(label, "SELECT table_name FROM duckdb_tables()").splitlines()
    assert "iInstSD" in tables
    assert query(label, "SELECT " + "+".join(f'(SELECT count(*) FROM "{table}")' for table in tables)) == "0"
    audit[f"real_duplicate_rollback_empty_tables_{enabled}"] = len(tables)

with ThreadPoolExecutor(max_workers=7) as workers:
    checks = [workers.submit(run, "oracle", 0, "native", edge, cpu=10)]
    for check in (check_probe, check_optional, check_duplicate):
        checks.extend(workers.submit(check, enabled) for enabled in (0,1))
    for check in checks:
        check.result()
oracle = sha(out / "oracle.def")
assert all(sha(out / f"edge-{enabled}.def") == oracle for enabled in (0,1))
audit["edge_roundtrip_sha256"] = oracle
audit["optional_halo_and_route_halo"] = "both paths PASS"
(out / "audit.json").write_text(json.dumps(audit, indent=2) + "\n")
