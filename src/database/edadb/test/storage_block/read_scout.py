"""Short diagnostics only: isolate configuring the already-requested thread count before open."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as pairs
from instance_window.check import DUCK, audit_pair, fresh

GATE = Path("/tmp/pin-batch-check-v1/manifest.json")
HISTORY = HERE.parent/"pin_batch/results/stages"


def run(args, gate, probe, design, phase, early, index):
    folder = args.out/f"{design}-{phase}-{index}-{early}"
    folder.mkdir()
    accepted = gate["cases"][design]
    source = pairs.WORK/"result"/pairs.DESIGNS[design]
    existing = Path(accepted["database"]["path"])
    database = existing if phase == "read" else folder/"new.db"
    export, log = folder/"export.def", folder/"product.log"
    env = dict(pairs.environment(), INPUT_DEF=str(source), PERF_MODE=phase, EDADB_DB_PATH=str(database),
               OUTPUT_DEF=str(export), EDADB_STAGE_TIMING="1", READ_SCOUT_EARLY_ONE=str(early), LD_PRELOAD=str(probe))
    if phase == "write":
        env["EDADB_DUCKDB_NESTED_ROOT"] = "iNetSD"
    database.read_bytes() if phase == "read" else source.read_bytes()
    with log.open("x") as stream:
        subprocess.run(["taskset", "-c", str(args.cpu), args.binary, "-script", pairs.TCL], cwd=folder, env=env,
                       stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=120)
    command_ms, timers = pairs.parse(log, phase, True)
    content = log.read_text()
    (flag, created, open_us, path), = re.findall(r"^SCOUT_OPEN\t(\d+)\t(\d+)\t(\d+)\t([^\n]+)$", content, re.M)
    (joined, set_us), = re.findall(r"^SCOUT_SET\t(\d+)\t(\d+)$", content, re.M)
    if int(flag) != early or Path(path) != database or int(joined) != int(created) or (early and int(created)):
        raise ValueError(f"Inconsistent startup counts: {log}")
    result = dict(design=design, phase=phase, early=early, created=int(created), joined=int(joined),
                  open_ms=int(open_us)/1000, set_ms=int(set_us)/1000, command_ms=command_ms,
                  init_ms=timers["STAGE", "init"][0]/1e6, log=pairs.fingerprint(log))
    if phase == "read":
        result["export"] = pairs.fingerprint(export, accepted["ordered_def"]["sha256"])
    else:
        audit_pair(args, args.cpu, existing, database, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cpu", type=int, default=17)
    args = parser.parse_args()
    args.out = fresh(args.out)
    gate = json.loads(GATE.read_text())
    if gate["status"] != "PASS":
        raise ValueError("Expected accepted Pin batch")
    args.binary = Path(gate["identity"]["candidate"]["path"])
    args.cli = Path(gate["identity"]["cli"]["path"])
    probe = args.out/"scout.so"
    build = ["g++-10", "-std=c++17", "-O2", "-shared", "-fPIC", str(HERE/"read_scout.cpp"), "-I"+str(DUCK),
             "-L"+str(DUCK), "-Wl,-rpath,"+str(DUCK), "-lduckdb", "-ldl", "-o", str(probe)]
    subprocess.run(build, check=True)
    report = dict(status="RUNNING", diagnostic_only=True, cpu=args.cpu, binary=pairs.fingerprint(args.binary, gate["candidate_sha256"]),
                  sources=[pairs.fingerprint(path) for path in (HERE/"read_scout.cpp", Path(__file__).resolve(), pairs.TCL)],
                  gate=pairs.fingerprint(GATE), accepted_stages=pairs.fingerprint(HISTORY/"stages.tsv"),
                  build=build, database={}, samples=[])
    try:
        for design in ("filler", "routed_irt"):
            db = gate["cases"][design]["database"]
            report["database"][design] = pairs.fingerprint(Path(db["path"]), db["sha256"])
            sequence = (0, 1, 1, 0) if design == "filler" else (1, 0, 0, 1)
            for index, early in enumerate(sequence):
                report["samples"].append(run(args, gate, probe, design, "read", early, index))
        for early in (0, 1):
            report["samples"].append(run(args, gate, probe, "filler", "write", early, early))
        report["status"] = "PASS"
    finally:
        pairs.save(args.out/"manifest.json", report)


if __name__ == "__main__":
    main()
