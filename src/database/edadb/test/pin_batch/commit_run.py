"""Independent filler writes. No control/candidate pairing, warmups, or Tcl read benchmark."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from instance_window import time_pairs as common

PRODUCTS = {
    "control": ("/tmp/net-window-duck-v2", "acbe87178231963c2a23aa9af111eb2bd4ea2a46298b68bff722f108c7a2764b"),
    "candidate": ("/tmp/pin-batch-duck-v1", "e02b41406448fd11d882aa2fc7876d44d65830ea2b884faf7736683e04478d42"),
}


def run(args):
    out = args.out.resolve()
    if Path("/tmp") not in out.parents:
        raise ValueError("Use a fresh /tmp directory for the databases")
    out.mkdir()
    history = HERE.parent / "net_window/results/stages"
    reference = json.loads((history / "manifest.json").read_text())
    source, cli = reference["inputs"]["filler"], reference["duck_sql"]
    for item in [source, cli, *reference["drivers_and_lefs"]]:
        common.fingerprint(Path(item["path"]), item["sha256"])
    probe = out / "commit.so"
    sdk = Path("/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6")
    compile_cmd = ["g++", "-O2", "-std=c++17", "-shared", "-fPIC", "-I" + str(sdk),
                   str(HERE / "commit_probe.cpp"), "-o", str(probe), "-ldl"]
    subprocess.run(compile_cmd, check=True)
    audit = dict(host=platform.node(), kernel=platform.release(), cpu=16, strace=args.trace,
                 reference=common.fingerprint(history / "manifest.json"), input=source, cli=cli,
                 compiler=subprocess.check_output(["g++", "--version"], text=True).splitlines()[0],
                 compile=compile_cmd, files=[common.fingerprint(path) for path in
                 [probe, HERE / "commit_probe.cpp", Path(__file__), sdk / "duckdb.hpp", sdk / "libduckdb.so"]],
                 samples=[])
    for role in args.roles:
        folder, expected = PRODUCTS[role]
        binary, build = Path(folder) / "iEDA", Path(folder) / "build.json"
        info = json.loads(build.read_text())
        product = common.fingerprint(binary, expected)
        if info["binary_sha256"] != expected or info["engine"] != "duckdb":
            raise ValueError(build)
        if role == "candidate" and info["reference_sha256"] != PRODUCTS["control"][1]:
            raise ValueError("Incorrect candidate parent")
        for index in range(1, (1 if args.trace else 3) + 1):
            sample = out / f"{role}-{index}"
            sample.mkdir()
            db = sample / "filler.db"
            config = dict(INPUT_DEF=source["path"], PERF_MODE="write", EDADB_DB_PATH=str(db),
                          EDADB_STAGE_TIMING="1", EDADB_DUCKDB_NESTED_ROOT="iNetSD", LD_PRELOAD=str(probe))
            env = dict(common.environment(), **config)
            cmd = [str(binary), "-script", str(common.TCL)]
            if args.trace:
                cmd = ["strace", "-ff", "--seccomp-bpf", "-qq", "-ttt", "-T", "-yy", "-e",
                       "trace=fsync,fdatasync,clone,clone3", "-o", str(sample / "kernel"),
                       "-E", "LD_PRELOAD=" + str(probe), *cmd]
                del env["LD_PRELOAD"]
            with (sample / "run.log").open("x") as log:
                subprocess.run(cmd, cwd=sample, env=env, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=180)
            common.parse(sample / "run.log", "write", True)
            schema = common.schema(db, Path(cli["path"]), 16)
            if schema != json.loads((history / "schema.json").read_text()):
                raise ValueError("Stored schema differs from accepted nested layout")
            audit["samples"].append(dict(sample=sample.name, binary=product, build=common.fingerprint(build),
                config=dict(config, EDADB_BENCH_DUCKDB_THREADS=env["EDADB_BENCH_DUCKDB_THREADS"],
                            IEDA_EDADB_READ_MODE=env["IEDA_EDADB_READ_MODE"]), argv=cmd,
                log=common.fingerprint(sample / "run.log"), database_bytes=db.stat().st_size))
            common.save(out / "run.json", audit)
            print("write + nested schema verified:", sample, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("roles", choices=PRODUCTS, nargs="+")
    parser.add_argument("--trace", action="store_true", help="one extra all-TID kernel audit per binary")
    args = parser.parse_args()
    os.sched_setaffinity(0, {16})
    with Path("/tmp/pin-batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)
