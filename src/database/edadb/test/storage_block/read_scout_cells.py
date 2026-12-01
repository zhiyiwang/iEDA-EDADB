"""Count actual baseline fetchNull materializations; cross-check flat validity, never change a returned value."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from read_scout import DUCK, GATE, HERE, fresh, pairs
from core_relational.run import product


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--cpu", type=int, default=18)
    args = parser.parse_args()
    out = fresh(args.out)
    gate = json.loads(GATE.read_text())
    if gate["status"] != "PASS":
        raise ValueError("Expected accepted Pin batch")
    binary = Path(gate["identity"]["candidate"]["path"])
    fingerprint = pairs.fingerprint(binary, gate["candidate_sha256"])
    symbols = subprocess.check_output(["nm", "-S", binary], text=True)
    (start, size), = re.findall(r"^(\w+) (\w+) t _ZN5edadb15DbStatementImplILNS_13DbBackendTypeE2EE9fetchNullEi$", symbols, re.M)
    os.environ.update(READ_SCOUT_NULL_START=start, READ_SCOUT_NULL_SIZE=size)
    probe = out/"cells.so"
    source = HERE/"read_scout_cells.cpp"
    subprocess.run(["g++-10", "-std=c++17", "-O2", "-shared", "-fPIC", source, "-I"+str(DUCK),
                    "-L"+str(DUCK), "-Wl,-rpath,"+str(DUCK), "-lduckdb", "-ldl", "-o", probe], check=True)
    report = dict(binary=fingerprint, source=pairs.fingerprint(source), cpu=args.cpu, symbol=[start, size], cases={})
    for design in ("filler", "routed_irt"):
        case = gate["cases"][design]
        database = Path(case["database"]["path"])
        pairs.fingerprint(database, case["database"]["sha256"])
        product(binary, "read", out, design, pairs.WORK/"result"/pairs.DESIGNS[design], database,
                duck=True, cpu=args.cpu, count_probe=probe)
        log = out/(design+".log")
        counts, = re.findall(r"^SCOUT_CELLS\t(\d+\t\d+\t\d+\t\d+)$", log.read_text(), re.M)
        calls, flat, nulls, mismatches = map(int, counts.split())
        if not (0 < nulls < flat <= calls) or mismatches:
            raise ValueError(f"Inconsistent validity results: {log}")
        report["cases"][design] = dict(fetch_null=calls, flat=flat, flat_null=nulls, disagreements=mismatches,
                                       export=pairs.fingerprint(out/(design+".def"), case["ordered_def"]["sha256"]),
                                       log=pairs.fingerprint(log))
    pairs.save(out/"manifest.json", report)


if __name__ == "__main__":
    main()
