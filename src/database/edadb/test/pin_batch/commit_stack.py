"""One independent candidate write; syscall stacks only, never included in timings."""
import fcntl
from pathlib import Path
import subprocess
import sys
from commit_run import PRODUCTS, common

out = Path(sys.argv[1]).resolve()
if Path("/tmp") not in out.parents:
    raise ValueError("Use a new /tmp directory")
with Path("/tmp/pin-batch.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    out.mkdir()
    folder, expected = PRODUCTS["candidate"]
    binary = Path(folder) / "iEDA"
    common.fingerprint(binary, expected)
    env = dict(common.environment(), INPUT_DEF=str(common.WORK / "result/iPL_filler_result.def"), PERF_MODE="write",
               EDADB_STAGE_TIMING="1", EDADB_DUCKDB_NESTED_ROOT="iNetSD", EDADB_DB_PATH=str(out / "filler.db"))
    cmd = ["taskset", "-c", "16", "strace", "--seccomp-bpf", "-f", "-qq", "-yy", "-k", "-e",
           "trace=fsync,fdatasync", "-o", str(out / "stacks.txt"), str(binary), "-script", str(common.TCL)]
    with (out / "run.log").open("x") as log:
        subprocess.run(cmd, env=env, cwd=out, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=240)
    common.parse(out / "run.log", "write", True)
