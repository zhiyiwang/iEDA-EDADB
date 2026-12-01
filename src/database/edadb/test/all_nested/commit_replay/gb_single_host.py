"""Run a small four-route smoke and a single 10 GB design on a fresh host."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace

from gb_fixture import digest, generate
from gb_report import ROLES, capacity_speedups
from gb_trial import GIB, append, memory, native_or_db, reserve_bytes


def run(directory, workers):
    pack, add = directory/"product", directory/"add"
    codec, runtime = directory/"codec.so", directory/"runtime"
    control = json.loads((directory/"reference-config.json").read_text())
    identities = {"binaries": [digest(binary) for binary in (add/"bin/native", add/"bin/sqlite", pack/"bin/iEDA")],
                  "driver": digest(pack/"benchmark.tcl"), "library": digest(pack/"lib/libduckdb.so"), "codec": digest(codec)}
    if any(control[key] != value for key, value in identities.items()):
        raise ValueError("benchmark binaries or timed driver differ from the reference")
    peaks = {row["role"]: row["peak_bytes"] for line in (directory/"reference-trials.jsonl").read_text().splitlines()
             for row in [json.loads(line)] if row["scale"] == 1 and row["status"] == "verified"}
    if set(peaks) != set(ROLES):
        raise ValueError("missing verified 1 GB peaks for admission")
    host = os.uname().nodename
    os.environ["TCL_LIBRARY"] = str(directory/"tcl8.6")
    for size, label, target in [(0.001, "smoke", 1_000_000), (10, "formal", 10_000_000_000)]:
        work = directory/label
        work.mkdir()
        design = work/"design.def"
        if shutil.disk_usage(work).free < 9*target:
            raise RuntimeError("insufficient disk headroom")
        print(label, "generating", target, "bytes", flush=True)
        fixture = generate(pack/"def/routed_irt.def", design, target, workers)
        if label == "formal" and fixture != control["fixtures"]["10"]:
            raise ValueError("10 GB design differs from the archived input")
        design.with_suffix(".json").write_text(json.dumps(fixture)+"\n")
        info = dict(identities, host=host, fixtures={str(size):fixture}, cpu=2,
                    runtime_loader=digest(runtime/"ld-linux-x86-64.so.2"), threads=1, checkpoint_mib=1)
        (work/"capacity-config.json").write_text(json.dumps(info,indent=2)+"\n")
        args = SimpleNamespace(work=work, pack=pack, add=add, codec=codec, runtime=runtime, capacity=True)
        passed = set()
        for role in ROLES:
            row = dict(host=host, role=role, scale=size)
            available = memory()
            estimated = peaks[role]*fixture["tiles"]/control["fixtures"]["1"]["tiles"]
            if role != "native" and "native" not in passed:
                row.update(status="not_run", reason="native oracle unavailable")
            elif estimated > available-reserve_bytes(available, True) or shutil.disk_usage(work).free < 8*target:
                row.update(status="not_run", reason="insufficient memory or disk headroom", available=available)
            else:
                folder=work/role
                folder.mkdir()
                print(label, role, "started", flush=True)
                try:
                    row.update(native_or_db(args, size, role, design, folder))
                except Exception as error:
                    row.update(status="failed", reason=repr(error))
            append(work/"capacity.jsonl", row)
            temporary=work/"speedups.pending"
            with temporary.open("w") as stream, contextlib.redirect_stdout(stream):
                capacity_speedups(work,size)
            temporary.replace(work/"speedups.tsv")
            print(label, role, row["status"], row.get("reason",""), flush=True)
            if row["status"] == "verified":
                passed.add(role)
        if passed != set(ROLES):
            raise RuntimeError(f"{label}: {len(passed)}/4 routes verified; see capacity.jsonl")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--workers", type=int, default=16)
    options=parser.parse_args()
    run(options.directory.resolve(),options.workers)
