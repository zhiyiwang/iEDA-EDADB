"""One bounded, serial diagnostic; run with python3 -B and a NEW private /tmp directory."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

import bench

here = bench.HERE
raw = Path(sys.argv[1]).resolve()
assert raw.parent == Path("/tmp")
raw.mkdir(mode=0o700)
formal = json.loads((here / "results/bench-timing-v1-b4/manifest.json").read_bytes())
sha = "f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0"
assert formal["status"] == "PASS" and formal["binary"]["sha256"] == sha
assert bench.common.fingerprint(bench.PRODUCT, sha) == formal["binary"]
bench.accepted(json.loads((here / "results/bench-timing-v1-b4/gate.json").read_bytes()),
               formal["binary"], formal["build"], formal["inputs"])
for item in [formal["driver"], *formal["probes"], *formal["inputs"].values(), *formal["drivers"]]:
    bench.common.fingerprint(Path(item["path"]), item["sha256"])
driver = Path(formal["driver"]["path"])
probe = formal["probes"][0]["path"]
close = raw / "close.so"
subprocess.run(["g++", "-shared", "-fPIC", "-O2", here / "cost_now_close.cpp", "-ldl", "-o", close],
               env=dict(os.environ, TMPDIR=str(raw)), check=True)
cpu = formal["cpu"]
rows = []
with ExitStack() as stack:
    for name in bench.LOCKS:
        lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for index, design in enumerate(("filler", "routed_irt", "filler", "filler"), 1):
        source = formal["inputs"][design]
        folder = raw / f"{index}-{design}"
        folder.mkdir()
        db = folder / "design.db"
        for mode in ("write", "read"):
            bench.clock.prewarm([Path(source["path"]), *(Path(item["path"]) for item in formal["drivers"]
                                if Path(item["path"]).suffix in {".lef", ".tlef"}), *([db] if mode == "read" else [])])
            env = bench.environment(folder, source, mode, "all", "single", 1, f"{probe}:{close}")
            if mode == "read":
                env["LD_PRELOAD"] = str(close)
            env["EDADB_STAGE_TIMING"] = "1"
            assert env["EDADB_BENCH_DUCKDB_THREADS"] == "1" and "EDADB_DUCKDB_NESTED_ROOT" not in env
            times, = bench.barrier.wave([bench.PRODUCT, "-script", driver], [(folder, cpu, env)], mode, cpu)
            lines = (folder / (mode + ".log")).read_text(errors="replace").splitlines()
            if mode == "write":
                bench.write_receipt(lines, "single", 1)
            assert "EDADB_BENCH_CONFIG\tduckdb\tthreads\t1" in lines
            bench.standalone(db)
            rows.append(dict(index=index, design=design, mode=mode, db_bytes=db.stat().st_size, **times))
            bench.common.save(raw / "clocks.json", rows)
            print(index, design, mode, times["release_to_exit_ms"], flush=True)
