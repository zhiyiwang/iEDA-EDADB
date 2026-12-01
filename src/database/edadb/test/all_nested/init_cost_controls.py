"""After the product batch, in the same allocated serial slot."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import bench

raw = Path(sys.argv[1]).resolve()
assert raw.parent == Path("/tmp") and raw.stat().st_mode & 0o077 == 0
product = json.loads((raw / "product.json").read_bytes())
library = str(bench.DUCK / "libduckdb.so")
binary = raw / "control"
env = bench.common.environment()
env["TMPDIR"] = str(raw)
assert library in subprocess.check_output(["ldd", binary], env=env, text=True)
command = ["taskset", "-c", str(product[0]["clocks"]["timed_cpu"]), binary]
empty = raw / "empty.db"
assert not empty.exists()
with ExitStack() as stack:
    for name in bench.LOCKS:
        handle = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    subprocess.run([*command, empty, "create"], env=env, cwd=raw, check=True)
    checks = {name: bench.common.fingerprint(raw / (name + ".db")) for name in ("filler", "routed_irt", "empty")}
    assert all(checks[row["design"]] == row["db"] for row in product)
    with (raw / "controls.tsv").open("x") as output:
        print("round\tdesign\tversion\tpath\tmode\tthreads_before_set\ttables_after\tconfig_ns\topen_ns"
              "\tconnection_ns\tobserve_ns\tset_ns\tverify_ns", file=output)
        for block in range(6):
            designs = ["filler", "empty", "routed_irt"]
            for offset in range(3):
                name = designs[(block + offset) % 3]
                for mode in (("early", "default") if (offset + block) % 2 else ("default", "early")):
                    path = raw / (name + ".db")
                    bench.clock.prewarm([path])
                    row = subprocess.check_output([*command, path, mode], env=env, cwd=raw, text=True).strip()
                    version, seen, recorded, threads, count, *times = row.split("\t")
                    assert (version, seen, recorded) == ("v1.5.6", str(path), mode)
                    assert (int(threads) == 1 if mode == "early" else int(threads) > 1)
                    assert int(count) == (0 if name == "empty" else 15) and all(int(ns) >= 0 for ns in times)
                    print(block + 1, name, row, sep="\t", file=output, flush=True)
    for name, before in checks.items():
        path = Path(before["path"])
        bench.standalone(path)
        assert bench.common.fingerprint(path) == before
    print(time.strftime("%T"), "all 36 controls complete", flush=True)
