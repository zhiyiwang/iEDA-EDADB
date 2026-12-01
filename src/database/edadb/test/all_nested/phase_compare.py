"""Fresh-file filler phase comparison. Requires the accepted cross_engine products."""
import csv
import fcntl
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import cross_engine as cross
from bench import barrier, clock, common, environment, require


def timer_row(folder, role, mode, wall):
    lines = (folder / (mode + ".log")).read_text().splitlines()
    prefix = {"native": "native_def", "sqlite": "edadb", "duckdb": "edadb"}[role]
    command, = [int(line.split("\t")[2]) / 1000 for line in lines
                if line.startswith(f"EDADB_PERF\t{prefix}_{mode}\t")]
    stages = {}
    for line in lines:
        if line.startswith(("EDADB_STAGE\t", "EDADB_DETAIL\t")):
            kind, op, name, unit, ns, *_ = line.split("\t")
            require(op == mode and unit == "ns" and (kind, name) not in stages, f"unexpected stage {line}")
            stages[kind, name] = int(ns) / 1e6
    row = dict(command_ms=command, through_exit_ms=wall, init_ms=None, create_ex_commit_ms=None,
               data_ex_commit_ms=None, schema_commit_ms=None, data_commit_ms=None, remainder_ms=None)
    if role == "native":
        require(not stages, "native DB stage?")
        return row
    stage = lambda name: stages["EDADB_STAGE", name]
    detail = lambda name: stages["EDADB_DETAIL", name]
    write = mode == "write"
    schema_commit = detail("schema.commit") if write and role == "sqlite" else 0.
    commit = detail("adapter.transaction.commit") if write else 0.
    if write and role == "duckdb":
        cross.bench.write_receipt(lines, "single", 1)
        require(("EDADB_DETAIL", "schema.commit") not in stages, "unexpected split schema")
    init, create, data = stage("init"), stage("create") - schema_commit, stage(mode) - commit
    rem = command - (init + create + data + schema_commit + commit)
    require(min(init, create, data, rem) >= -0.002, f"non-additive {folder} {row}")
    row.update(init_ms=init, create_ex_commit_ms=create, data_ex_commit_ms=data,
               schema_commit_ms=schema_commit, data_commit_ms=commit, remainder_ms=rem)
    return row


def run(out):
    info = cross.identity()
    source = info["inputs"]["filler"]
    cpu = info["cpu"]
    raw = Path(tempfile.mkdtemp(prefix="ieda-phases-"))
    out.mkdir(parents=True, exist_ok=False)
    cross.drivers(raw)
    cpus, _ = barrier.allocate(cpu, len(cross.ROLES))
    context = dict(products=info["products"], input=source, drivers=info["drivers"], cpu=cpu, raw=str(raw),
                   runner=common.fingerprint(Path(__file__).resolve()), warmup=1, formal=3)
    manifest = out / "manifest.json"
    receipts = []
    common.save(manifest, dict(**context, status="RUNNING"))
    try:
        with ExitStack() as stack, (out / "samples.tsv").open("x") as stream:
            for name in cross.bench.LOCKS:
                lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            writer = None
            for block in range(4):
                order = cross.ROLES[block % 3:] + cross.ROLES[:block % 3]
                folders = {role: raw / f"{block}-{role}" for role in order}
                for folder in folders.values():
                    folder.mkdir()
                    cross.clean(folder / "design.db", fresh=True)
                rows = []
                for mode in ("write", "read"):
                    inputs = [Path(item["path"]) for item in info["drivers"] if Path(item["path"]).suffix in (".lef", ".tlef")]
                    clock.prewarm([Path(source["path"]), *inputs, *([folders[r]/"design.db" for r in cross.ROLES[:2]] if mode == "read" else [])])
                    jobs = []
                    for role, setup in zip(order, cpus, strict=True):
                        folder = folders[role]
                        if mode == "write" and role == "duckdb":
                            env = environment(folder, source, mode, "all", "single", 1, info["probe"]["path"])
                        else:
                            env = environment(folder, source, "read")
                            env["PERF_MODE"] = mode
                        env.update(EDADB_STAGE_TIMING="0" if role == "native" else "1",
                                   PRODUCT=info["products"][role]["path"],
                                   DRIVER=str(raw / ("native.tcl" if role == "native" else "database.tcl")))
                        jobs.append((folder, setup, env))
                    clocks = barrier.wave(["/bin/sh", "-c", 'exec "$PRODUCT" -script "$DRIVER"'], jobs, mode, cpu)
                    for role, sample in zip(order, clocks, strict=True):
                        row = timer_row(folders[role], role, mode, sample["release_to_exit_ms"])
                        rows.append(dict(block=block, role=role, mode=mode, **row))
                native = folders["native"] / "export.def"
                common.fingerprint(native, source["native_export_sha256"])
                with ThreadPoolExecutor(2) as pool:
                    checks = [pool.submit(cross.verify, info, source, role, folders[role], setup, native)
                              for role, setup in zip(cross.ROLES[:2], cpus)]
                    receipts.append(dict(block=block, **{role: check.result() for role, check in
                                                         zip(cross.ROLES[:2], checks, strict=True)}))
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
                    writer.writeheader()
                writer.writerows(rows)
                stream.flush()
    except BaseException as error:
        common.save(manifest, dict(**context, status="FAIL", error=repr(error)))
        raise
    common.save(manifest, dict(**context, status="PASS", verification=receipts,
                               samples=common.fingerprint(out / "samples.tsv")))


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
