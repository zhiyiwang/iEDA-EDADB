"""Trace independent writes from process start to exit; no formal timing lock."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as common

BASE = "/tmp/pin-batch-duck-v1/iEDA"
BASE_SHA = "e02b41406448fd11d882aa2fc7876d44d65830ea2b884faf7736683e04478d42"
TRACE = ("write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,msync,syncfs,sync_file_range,"
         "close,ftruncate,fallocate,unlink,unlinkat,rename,renameat,renameat2,"
         "io_setup,io_submit,io_uring_setup,io_uring_enter,copy_file_range,sendfile,splice,exit_group")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=Path(BASE))
    parser.add_argument("--sha", help="optional extra pin in addition to build.json")
    parser.add_argument("--block-size", type=int)
    parser.add_argument("--start-one", action="store_true", help="set EDADB_DUCKDB_THREADS=1 before opening DuckDB")
    parser.add_argument("--designs", nargs="+", choices=common.DESIGNS, default=list(common.DESIGNS))
    args = parser.parse_args()
    os.sched_setaffinity(0, {16})
    out = args.out.resolve()
    if Path("/tmp") not in out.parents:
        parser.error("Use a new /tmp directory")
    out.mkdir()
    product = args.binary.resolve()
    build_file = product.parent / "build.json"
    build = json.loads(build_file.read_text())
    if build["engine"] != "duckdb" or ((args.block_size or args.start_one) and build["reference_sha256"] != BASE_SHA):
        raise ValueError("Wrong engine or candidate parent")
    binary = common.fingerprint(product, build["binary_sha256"])
    if product == Path(BASE) and binary["sha256"] != BASE_SHA or args.sha and binary["sha256"] != args.sha:
        raise ValueError("Binary SHA pin mismatch")
    probe = out / "io_bound.so"
    subprocess.run(["g++", "-O2", "-shared", "-fPIC", HERE / "io_bound.cpp", "-ldl", "-o", probe], check=True)
    manifest = dict(binary=binary, build=common.fingerprint(build_file), runner=common.fingerprint(Path(__file__)),
                    cpu=sorted(os.sched_getaffinity(0)), preload=common.fingerprint(probe),
                    source=common.fingerprint(HERE / "io_bound.cpp"), driver=common.fingerprint(common.TCL), samples={})
    for design in args.designs:
        sample = out / design
        sample.mkdir()
        db = sample / "design.db"
        source = common.WORK / "result" / common.DESIGNS[design]
        env = dict(common.environment(), EDADB_DB_PATH=str(db), EDADB_DUCKDB_NESTED_ROOT="iNetSD",
                   EDADB_STAGE_TIMING="1", INPUT_DEF=str(source), PERF_MODE="write")
        if args.block_size:
            env["EDADB_DUCKDB_BLOCK_SIZE"] = str(args.block_size)
        if args.start_one:
            env["EDADB_DUCKDB_THREADS"] = "1"
        cmd = ["strace", "-ff", "--seccomp-bpf", "-qq", "-ttt", "-T", "-yy", "-s", "96",
               "-e", "trace="+TRACE, "-E", "LD_PRELOAD="+str(probe), "-o", str(sample / "sys"),
               binary["path"], "-script", str(common.TCL)]
        with (sample / "write.log").open("x") as log:
            subprocess.run(cmd, cwd=sample, env=env, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        common.parse(sample / "write.log", "write", True)
        manifest["samples"][design] = dict(input=common.fingerprint(source), argv=cmd, db=str(db),
            db_bytes=db.stat().st_size, log=common.fingerprint(sample / "write.log"),
            env={key: val for key,val in env.items() if key.startswith(("EDADB_", "IEDA_", "PERF_", "INPUT_"))})
        common.save(out / "manifest.json", manifest)
        print("traced", design, sample, flush=True)
