"""One old mixed-product control per failed same-process sequence; never a timing or acceptance gate."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import json
from pathlib import Path
import shutil
import signal
import sys

sys.dont_write_bytecode = True
import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("failed_gate", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--wait-for-slot", action="store_true")
    args = parser.parse_args()
    with ExitStack() as stack:
        for name in check.LOCKS:
            file = stack.enter_context(Path("/tmp", name+".lock").open("a"))
            fcntl.flock(file, fcntl.LOCK_EX | (0 if args.wait_for_slot else fcntl.LOCK_NB))
        out = args.out.resolve()
        check.pin.require(Path("/tmp") in out.parents, "work only on a new /tmp path")
        out.mkdir()
        failed = json.loads(args.failed_gate.read_bytes())
        driver = check.HERE/"check_reentry.tcl"
        prior, = (item for item in failed["scripts"] if Path(item["path"]).name == "check_borrow.tcl")
        binary = Path("/tmp/nested-inline-duck-v2/iEDA")
        fixture = json.loads(check.REFERENCE.read_bytes())["cases"]["design_fields"]
        probe = check.pin.fingerprint(check.PROBE, check.PROBE_SHA)
        source = check.pin.locked(fixture["source"])
        original = check.pin.locked(fixture["default_database"])
        result = dict(phase="diagnostic-not-gate", binary=check.pin.fingerprint(binary,
                      "2def14ca55ce20644e587e69469161f7f591990a6359100ab85945a8eb383876"),
                      driver=check.pin.fingerprint(driver, prior["sha256"]), source=source, source_database=original,
                      failed_gate=check.pin.fingerprint(args.failed_gate), fault_probe=probe, cases={})

        def replay(kind):
            label = "protect-"+kind
            case = failed["cases"][label]
            check.pin.require(case["status"] == "FAIL" and case["borrow"]["exit"] < 0, "expected a captured signal")
            folder = out/label
            folder.mkdir()
            db = folder/"original.db"
            shutil.copyfile(original["path"], db)
            env = dict(check.environment(), OWNER_TEST=kind, EDADB_DB_PATH=str(db), INPUT_DEF=source["path"],
                       OUTPUT_DEF=str(folder/"borrow.def"), IEDA_EDADB_SNAPSHOT_TXN="single", EDADB_STAGE_TIMING="1",
                       EDADB_DUCKDB_NESTED_ROOT="iNetSD,iPinSD", LD_PRELOAD=probe["path"])
            row = dict(candidate_exit=case["borrow"]["exit"])
            lines = check.process(args, folder, "baseline", [binary, "-script", driver], env, "OWNER_OK", row)
            code = row["baseline"]["exit"]
            row.update(signal=signal.Signals(-code).name if code < 0 else None, same_exit=code == row["candidate_exit"],
                       repeated_service=any("s_def_service is already set" in line for line in lines),
                       last_lines=lines[-8:])
            return label, row

        with ThreadPoolExecutor(2) as pool:
            result["cases"] = dict(pool.map(replay, ("file", "memory")))
        check.pin.save(out/"observation.json", result)
        print(out/"observation.json", flush=True)


if __name__ == "__main__":
    main()
