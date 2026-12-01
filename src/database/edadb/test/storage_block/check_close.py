"""Unmodified product, no LD_PRELOAD: compare the failing write with the unset block option."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
import check
from check import pin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="pin_branches")
    parser.add_argument("--out", type=Path, default=Path("/tmp/storage-block-close-16k-v1"))
    parser.add_argument("--candidate", type=Path, default=Path("/tmp/storage-block-duck-v1/iEDA"))
    parser.add_argument("--block-size", type=int, default=16384)
    parser.add_argument("--stack-only", action="store_true")
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    out = args.out.resolve()
    pin.require(Path("/tmp") in out.parents and 1 <= args.repeats <= 5, "Invalid diagnostic output/repeats")
    out.mkdir()
    cpu = min(os.sched_getaffinity(0))
    previous = json.loads(check.BASE.read_bytes())
    pin.fingerprint(check.BASE, check.BASE_SHA)
    args.candidate_sha256 = None
    binary, build = check.candidate_build(args, previous["candidate_sha256"])
    oracle = (previous["cache"] | previous["rollback"])[args.case]
    source = pin.locked(oracle["source"])
    expected = pin.locked(oracle["native"])["sha256"]
    report = dict(candidate=binary, build=build, source=source, cpu=cpu, ld_preload=None, runs={})
    args.cli = Path(pin.locked(previous["identity"]["cli"])["path"])
    labels = ["stack"] if args.stack_only else ["default-unset"]+[f"small-{index+1}" for index in range(args.repeats)]
    for label in labels:
        folder = out/label
        folder.mkdir()
        db = folder/"candidate.db"
        env = pin.clean_env()
        env.pop("PB_FAIL_LEAF", None)
        pin.require("LD_PRELOAD" not in env and "EDADB_DUCKDB_BLOCK_SIZE" not in env, "Unclean test environment")
        env.update(PB_MODE="write", INPUT_DEF=source["path"], OUTPUT_DEF=str(folder/"unused.def"),
                   EDADB_DB_PATH=str(db), EDADB_DUCKDB_NESTED_ROOT=pin.NET)
        if label != "default-unset":
            env["EDADB_DUCKDB_BLOCK_SIZE"] = str(args.block_size)
        command = ["taskset","-c",str(cpu)]
        if args.stack_only:
            command += ["gdb","-q","-nx","-batch","-ex","set disable-randomization off","-ex","set print thread-events off",
                        "-ex","run","-ex","bt 50","--args"]
        command += [args.candidate,"-script",pin.HERE/"check.tcl"]
        log = folder/"write.log"
        with log.open("x") as stream:
            proc = subprocess.run(command, cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=300)
        lines = log.read_text(errors="replace").splitlines()
        row = report["runs"][label] = dict(block_env=env.get("EDADB_DUCKDB_BLOCK_SIZE"), returncode=proc.returncode,
                                           tcl_write_returned="PB_OK" in lines, log=pin.fingerprint(log))
        if args.stack_only:
            row["signal_and_stack"] = [line for line in lines if "received signal" in line or line.startswith("#")]
        elif proc.returncode == 0:
            row["blocks"] = check.block_info(args,cpu,db,args.block_size if label != "default-unset" else check.DEFAULT)
            pin.command(args.candidate, "read", folder, "read-unset", Path(source["path"]), db, cpu)
            row["read_unset"] = pin.fingerprint(folder/"read-unset.def",expected)
        for file in (db,Path(str(db)+".wal")):
            if file.is_file():
                row[file.name] = pin.fingerprint(file)
        pin.save(out/"manifest.json",report)
        print(label, proc.returncode, row["tcl_write_returned"], flush=True)


if __name__ == "__main__":
    main()
