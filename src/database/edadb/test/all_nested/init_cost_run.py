"""Serial read-only diagnostic. Private copies of files from the prior stage batch."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import time

import bench

raw = Path(sys.argv[1]).resolve()
assert raw.parent == Path("/tmp") and raw.stat().st_mode & 0o077 == 0
formal = json.loads((bench.HERE / "results/bench-timing-v1-b4/manifest.json").read_bytes())
sha = "f28957bdccb572e4c8a20f3bb515f5380090b6633c99eacdbd032229f9f0cff0"
fingerprint = bench.common.fingerprint
assert fingerprint(bench.PRODUCT, sha) == formal["binary"]
for item in [formal["driver"], formal["build"], formal["gate"], *formal["drivers"],
             *formal["inputs"].values(), *formal["tools"]]:
    fingerprint(Path(item["path"]), item["sha256"])
bench.accepted(json.loads(Path(formal["gate"]["path"]).read_bytes()), formal["binary"], formal["build"], formal["inputs"])
cpu = formal["cpu"]
probe = raw / "probe.so"
rows = []
with ExitStack() as stack:
    for name in bench.LOCKS:
        handle = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for index, design in enumerate(("filler", "routed_irt", "filler", "filler"), 1):
        source = formal["inputs"][design]
        number = 1 if design == "filler" else 2
        original = Path(f"/tmp/cost-now-1221/{number}-{design}/design.db")
        db = raw / (design + ".db")
        bench.standalone(original)
        if not db.exists():
            shutil.copyfile(original, db)
        before = fingerprint(db, fingerprint(original)["sha256"])
        folder = raw / str(index)
        folder.mkdir()
        env = bench.environment(folder, source, "read")
        env.update(LD_PRELOAD=str(probe), EDADB_DB_PATH=str(db), EDADB_STAGE_TIMING="1")
        bench.clock.prewarm([db, Path(source["path"]), *(Path(item["path"]) for item in formal["drivers"]
                             if Path(item["path"]).suffix in {".lef", ".tlef"})])
        print(time.strftime("%T"), index, design, "starting", flush=True)
        clocks, = bench.barrier.wave([bench.PRODUCT, "-script", formal["driver"]["path"]],
                                     [(folder, cpu, env)], "read", cpu)
        log = folder / "read.log"
        bench.common.parse(log, "read", True)
        lines = log.read_text().splitlines()
        assert f"INIT_SOURCE\t{db}\t{bench.DUCK}/libduckdb.so\t1" in lines
        calls = [line.split("\t") for line in lines if line.startswith("INIT_CALL\t")]
        assert [entry[1] for entry in calls] == ["open", "connection", "set", "verify"]
        stamps = [int(value) for entry in calls for value in entry[2:]]
        assert clocks["release_ns"] < stamps[0] and stamps == sorted(set(stamps)) and stamps[-1] < clocks["exit_ns"]
        assert fingerprint(db) == before
        bench.standalone(db)
        rows.append(dict(index=index, design=design, original=fingerprint(original), db=before, log=fingerprint(log),
                         probe=fingerprint(probe), clocks=clocks, records=[line for line in lines if line.startswith(
                             ("INIT_", "EDADB_STAGE", "EDADB_DETAIL\tread\tadapter.init", "EDADB_DETAIL\tread\tadapter.helper_init",
                              "EDADB_BENCH_CONFIG", "EDADB_PERF"))]))
        (raw / "product.json").write_text(json.dumps(rows, indent=2) + "\n")
        print(time.strftime("%T"), index, design, "OK", flush=True)
