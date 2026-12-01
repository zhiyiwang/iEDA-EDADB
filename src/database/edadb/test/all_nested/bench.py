"""Sky130 snapshot experiment. 'plan' is read-only; only released batches start iEDA."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
from statistics import median
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent))
import bench_barrier as barrier
from core_nested import storage
from instance_window import time_pairs as common
from storage_block import pairs as clock

PRODUCT = Path("/tmp/all-nested-snapshot-v1/iEDA")
REFERENCE = HERE.parent / "nested_inline/results/formal/nested-inline-v2-formal-3way/manifest.json"
REFERENCE_SHA = "04ac3c5c381cd5363de42a6b2dbc54ba50ff9e4417354ae62e97165ce7d13927"
DUCK = Path("/home/zhiyiwang/cs/db/duckdb/sources/v1.5.6")
SYNC_SRC = HERE.parent / "pin_batch/commit_probe.cpp"
SELECTORS = {"all": None, "mixed": "iNetSD,iPinSD", "rel": ""}
CELLS = (("single", 1), ("single", 16), ("split", 1), ("split", 16))
COLLECTIONS = set("iDieSD iTrackGridSD iVia iRegion iPinSD iBlockageSD iSlotSD iGroupSD iFillSD iSpecNetSD iNetSD".split())
ROOTS = COLLECTIONS | {"iDesign", "iRow", "iGCellGrid", "iInstSD"}
LOCKS = ("pin-batch", "net-window-pairs", "all-nested-snapshot")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def schedule(block, design_idx, layouts, anchor=False):
    for step in (0, 1, 3, 2):
        index = (step + block - 1 + 2 * design_idx) % 4
        active = [role for role in layouts if role != "rel" or not anchor or CELLS[index] == ("split", 16)]
        roles = active[::-1] if design_idx else active
        offset = (block - 1 + index) % len(roles)
        for role in roles[offset:] + roles[:offset]:
            yield role, *CELLS[index]


def workloads():
    common.fingerprint(REFERENCE, REFERENCE_SHA)
    ref = json.loads(REFERENCE.read_bytes())
    for design, filename in common.DESIGNS.items():
        item = ref["inputs"][design]
        path = common.WORK / "result" / filename
        require(str(path) == item["path"], f"Wrong DEF path: {item}")
        common.fingerprint(path, item["sha256"])
    for item in [*ref["drivers"], ref["cli"]]:
        common.fingerprint(Path(item["path"]), item["sha256"])
    return ref


def accepted(gate, binary, build, inputs):
    require((gate.get("phase"), gate.get("status")) == ("candidate", "PASS")
            and gate.get("binary") == binary and gate.get("build") == build,
            "Need the all_nested candidate PASS gate for this exact product and build.json")
    require(all(row["status"] == "PASS" for row in gate["cases"].values()), "Gate contains failed case")
    require({"rollback-single", "rollback-split"} <= gate["cases"].keys(), "Missing snapshot rollback gates")
    for design, source in inputs.items():
        case = gate["cases"][design]
        require(case["write_env"] == {} and set(case["catalog"]["payloads"]) == COLLECTIONS
                and set(case["catalog"]["tables"]) == ROOTS and case["source"]["sha256"] == source["sha256"] and
                case["native_sha256"] == case["ordered"]["def"]["sha256"] == source["native_export_sha256"],
                f"Gate does not cover the ordered native export for {design}")


def identity(args, ref):
    binary = common.fingerprint(PRODUCT, args.verified_sha256)
    build_path = PRODUCT.with_name("build.json")
    build = common.fingerprint(build_path)
    build_data = json.loads(build_path.read_bytes())
    require(build_data["binary_sha256"] == binary["sha256"] and build_data["engine"] == "duckdb"
            and binary["sha256"] != ref["binary"]["sha256"], "Not the new DuckDB build")
    cache = Path("/tmp/edadb-sky130-duckdb-20261117/build/CMakeCache.txt")
    require("CMAKE_BUILD_TYPE:STRING=Release" in cache.read_text().splitlines()
            and all(Path(cwd).is_relative_to(cache.parent) and "-O3" in argv
                    for cwd, argv in build_data["commands"].values()) and "-O3" in build_data["link_command"],
            "Expected the optimized Release build recipes")
    gate = common.fingerprint(args.gate)
    accepted(json.loads(args.gate.read_bytes()), binary, build, ref["inputs"])
    require(socket.gethostname() == ref["host"], f"Need {ref['host']}")
    for executable in (PRODUCT, ref["cli"]["path"]):
        libs = subprocess.check_output(["ldd", executable], env=common.environment(), text=True)
        matches = re.findall(r"^\s*libduckdb\.so\s+=>\s+(\S+)", libs, re.M)
        require(len(matches) == 1 and Path(matches[0]).samefile(DUCK / "libduckdb.so"),
                f"Wrong DuckDB v1.5.6 library for {executable}")
    paths = [Path(__file__).resolve(), HERE / "bench_checkpoint.cpp", DUCK / "duckdb.hpp",
             DUCK / "libduckdb.so", Path(shutil.which("g++")).resolve(),
             *(Path(module.__file__) for module in (common, clock, storage, barrier))]
    if args.mode == "sync":
        paths.append(SYNC_SRC)
    inputs = {key: {field: item[field] for field in ("path", "sha256", "native_export_sha256", "def_bytes")}
              for key, item in ref["inputs"].items()}
    return dict(binary=binary, build=build, gate=gate, release_cache=common.fingerprint(cache), reference=common.fingerprint(REFERENCE),
                tools=[common.fingerprint(path) for path in paths], inputs=inputs,
                drivers=ref["drivers"], sql_cli=ref["cli"], cpu=ref["cpu"], host=ref["host"])


def probes(raw, sync):
    products = []
    for source in [HERE / "bench_checkpoint.cpp"] + ([SYNC_SRC] if sync else []):
        dest = raw / (source.stem + ".so")
        argv = ["g++", "-std=c++17", "-O2", "-shared", "-fPIC", "-I" + str(DUCK), str(source), "-ldl", "-o", str(dest)]
        subprocess.run(argv, check=True, env=dict(common.environment(), TMPDIR=str(raw)))
        products.append(dict(argv=argv, **common.fingerprint(dest)))
    return products


def environment(folder, source, mode, layout=None, txn=None, mib=None, preload=None):
    env = common.environment()
    for key in list(env):
        if key.startswith(("BENCH_", "PIN_", "PB_", "NI_", "PAIRS_")):
            del env[key]
    env.update(PERF_MODE=mode, INPUT_DEF=source["path"], EDADB_DB_PATH=str(folder / "design.db"),
               OUTPUT_DEF=str(folder / "export.def"), EDADB_STAGE_TIMING="0", EDADB_DUCKDB_THREADS="1",
               TMPDIR=str(folder))
    if mode == "write":
        env.update(IEDA_EDADB_SNAPSHOT_TXN=txn, BENCH_CHECKPOINT_MIB=str(mib), LD_PRELOAD=preload)
        if SELECTORS[layout] is not None:
            env["EDADB_DUCKDB_NESTED_ROOT"] = SELECTORS[layout]
    return env


def write_receipt(lines, txn, mib):
    checks = [line for line in lines if line.startswith(("BENCH_TXN\t", "BENCH_CHECKPOINT\t"))]
    expected = ["BENCH_CHECKPOINT\t%d.0 MiB" % mib]
    expected += ["BENCH_TXN\tBEGIN TRANSACTION;", "BENCH_TXN\tCOMMIT;"] * (1 if txn == "single" else 2)
    require(checks == expected, f"Unexpected same-session threshold / explicit txn receipt: {checks}")


def sync_counts(lines, db):
    counts = dict(db_fsync=0, db_fdatasync=0, wal_fsync=0, wal_fdatasync=0)
    paths = {str(db): "db", str(db) + ".wal": "wal"}
    for line in lines:
        fields = line.split("\t")
        if fields[0] != "COMMIT_EVENT" or fields[1] not in ("fsync", "fdatasync"):
            continue
        require(len(fields) == 12 and fields[-2] == "0" and fields[-1] != "?", f"Bad sync event: {line}")
        path = fields[-1].removesuffix(" (deleted)")
        if path in paths:
            counts[paths[path] + "_" + fields[1]] += 1
    require(sum(counts.values()) > 0, f"No DB/WAL sync observed: {db}")
    return dict(total_sync=sum(counts.values()), **counts)


def layout_receipt(schema, layout):
    payload = "__edadb_children_v1"
    packed = {name for name, cols in schema.items() if payload in cols}
    children = set(schema) - ROOTS
    expected = {"all": COLLECTIONS, "mixed": {"iNetSD", "iPinSD"}, "rel": set()}[layout]
    require(ROOTS <= schema.keys() and expected == packed
            and all(schema[name][payload].startswith("STRUCT(") and "[]" in schema[name][payload] for name in packed),
            "Wrong payload roots")
    owners = {name.split("_", 1)[0] for name in children}
    require(owners == COLLECTIONS - expected and len(schema) == {"all": 15, "mixed": 31, "rel": 41}[layout],
            f"Wrong physical {layout} tables: {sorted(schema)}")
    return dict(table_count=len(schema), payload_roots=",".join(sorted(packed)))


def native(raw, name, source, cpu):
    folder = raw / ("native-" + name)
    folder.mkdir()
    with (folder / "native.log").open("x") as stream:
        subprocess.run(["taskset", "-c", str(cpu), PRODUCT, "-script", common.TCL], cwd=folder,
                       env=environment(folder, source, "native"), stdout=stream, stderr=subprocess.STDOUT,
                       check=True, timeout=600)
    return common.fingerprint(folder / "export.def", source["native_export_sha256"])


def standalone(db):
    require(db.is_file() and db.stat().st_size > 0 and not os.path.lexists(str(db) + ".wal"),
            f"Expected standalone closed DB: {db}")


def measure_group(raw, info, rows, preload, native_sha, sync, cpus):
    source = info["inputs"][rows[0]["design"]]
    warm = [Path(source["path"]), *(Path(item["path"]) for item in info["drivers"]
                                    if Path(item["path"]).suffix in (".lef", ".tlef"))]
    trials = []
    for row, setup_cpu in zip(rows, cpus, strict=True):
        folder = raw / "{design}-{block}-{layout}-{txn}-{mib}".format(**row)
        folder.mkdir(mode=0o700)
        db = folder / "design.db"
        require(not os.path.lexists(db) and not os.path.lexists(str(db) + ".wal"), f"Not a fresh DB: {db}")
        trials.append((row, folder, setup_cpu, db, []))
    for command in (["write"] if sync else ["write", "read"]):
        clock.prewarm(warm + ([trial[3] for trial in trials] if command == "read" else []))
        jobs = [(folder, setup_cpu, environment(folder, source, command, row["layout"], row["txn"], row["mib"], preload))
                for row, folder, setup_cpu, db, observations in trials]
        measurements = barrier.wave([PRODUCT, "-script", raw / "completion.tcl"], jobs, command, info["cpu"])
        for (row, folder, setup_cpu, db, observations), times in zip(trials, measurements, strict=True):
            standalone(db)
            if command == "write":
                lines = (folder / "write.log").read_text(errors="replace").splitlines()
                write_receipt(lines, row["txn"], row["mib"])
            if sync:
                common.parse(folder / "write.log", "write", False)
                observations.append(dict(**sync_counts(lines, db), setup_cpu=setup_cpu, timed_cpu=info["cpu"],
                                         pinned_threads=times["pinned_threads"]))
            else:
                elapsed, _ = common.parse(folder / (command + ".log"), command, False)
                require(elapsed <= times["release_to_exit_ms"] + 0.001, f"Tcl time exceeds full time: {folder}")
                observations.append(dict(command=command, tcl_ms=elapsed, **times))

    def verify(trial):
        row, folder, setup_cpu, db, observations = trial
        env = environment(folder, source, "read")
        clock.execute(str(PRODUCT), common.TCL, folder, "verify", env, setup_cpu, False)
        standalone(db)
        export = common.fingerprint(folder / "export.def", native_sha)
        receipt = layout_receipt(storage.Oracle(info["sql_cli"]["path"], setup_cpu, stored=db).schema("stored"), row["layout"])
        receipt.update(db_bytes=db.stat().st_size, write_log_sha256=common.sha(folder / "write.log"),
                       raw=str(folder), verified_export_sha256=export["sha256"])
        return [dict(**row, **item, **receipt) for item in observations]

    with ThreadPoolExecutor(max_workers=len(trials)) as workers:
        return [row for result in workers.map(verify, trials) for row in result]


def summarize(rows):
    groups, contrasts = defaultdict(list), defaultdict(list)
    by_block = defaultdict(dict)
    for row in rows:
        if not row["block"]:
            continue
        role = (row["layout"], row["txn"], row["mib"])
        for metric in ("release_to_exit_ms", "tcl_ms"):
            key = (row["design"], row["command"], metric)
            groups[key + role].append(row[metric])
            by_block[key + (row["block"],)][role] = row[metric]
    for (design, command, metric, block), values in by_block.items():
        for (layout, txn, mib), value in values.items():
            peers = ([("mixed", txn, mib), ("rel", txn, mib)] if layout == "all" else [])
            if txn == "single":
                peers.append((layout, "split", mib))
            if mib == 1:
                peers.append((layout, txn, 16))
            for peer in peers:
                if peer in values:
                    contrasts[design, command, metric, (layout, txn, mib), peer].append(
                        dict(block=block, ratio=value / values[peer], delta_ms=value - values[peer]))
    return dict(cells=[dict(design=design, command=command, metric=metric, layout=layout, txn=txn,
                            mib=mib, n=len(values), median_ms=median(values))
                       for (design, command, metric, layout, txn, mib), values in groups.items()],
                paired=[dict(design=design, command=command, metric=metric, numerator=role, denominator=peer,
                             pairs=values, median_ratio=median(item["ratio"] for item in values),
                             median_delta_ms=median(item["delta_ms"] for item in values))
                        for (design, command, metric, role, peer), values in contrasts.items()])


def report(out, context, summary):
    cells = defaultdict(dict)
    for row in summary["cells"]:
        if row["metric"] == "release_to_exit_ms":
            cells[row["design"], row["txn"], row["mib"], row["layout"]][row["command"]] = row["median_ms"]
    lines = ["# Sky130 snapshot timings", "", f"Binary SHA256: `{context['binary']['sha256']}`.",
             f"Correctness gate: `{context['gate']['path']}`. Raw files: `{context['raw']}`.", "",
             f"Medians of {context['formal_blocks']} formal blocks in milliseconds. Release to process exit includes final close; "
             "LEF setup, native DEF import/export and layout inspection are outside this clock.", "",
             "| Design | Txn | MiB | Layout | Write ms | Read ms |", "|---|---|---:|---|---:|---:|"]
    for (design, txn, mib, layout), values in sorted(cells.items()):
        lines.append(f"| {design} | {txn} | {mib} | {layout} | {values['write']:.3f} | {values['read']:.3f} |")
    lines.extend(["", "See `summary.json` for within-block ratios (numerator/denominator), signed deltas and "
                  "Tcl timings. `samples.tsv` includes the excluded warmup, both clocks, whole-process RSS, "
                  "DB size and native-export SHA. No sync diagnostics or prior batches enter these medians."])
    (out / "report.md").write_text("\n".join(lines) + "\n")


def run(args, ref, layouts, setup_cpus, coordinator):
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.batch), "Invalid new batch name")
    info = identity(args, ref)
    sync = args.mode == "sync"
    name = f"bench-{args.mode}-{args.batch}"
    raw, out = HERE / "bench-work" / name, HERE / "results" / name
    require(not raw.exists() and not out.exists(), "Refusing to resume, overwrite or pool an existing batch")
    raw.mkdir(mode=0o700)
    out.mkdir(parents=True)
    context = dict(**info, raw=str(raw), mode=args.mode, selectors={key: SELECTORS[key] for key in layouts},
                   relational_anchor=args.relational_anchor, setup_cpus=setup_cpus, coordinator_cpu=coordinator,
                   formal_blocks=0 if sync else args.blocks, warmups=0 if sync else 1,
                   argv=sys.argv, started_utc=datetime.now(timezone.utc).isoformat())
    manifest = out / "manifest.json"
    common.save(manifest, dict(status="RUNNING", **context))
    try:
        context["probes"] = probes(raw, sync)
        preload = ":".join(item["path"] for item in context["probes"])
        driver = raw / "completion.tcl"
        driver.write_text(clock.completion_driver(common.TCL.read_text()))
        context["driver"] = common.fingerprint(driver)
        for key in ("gate", "build"):
            dest = out / f"{key}.json"
            shutil.copyfile(info[key]["path"], dest)
            common.fingerprint(dest, info[key]["sha256"])
        context["native"] = {design: native(raw, design, source, info["cpu"]) for design, source in info["inputs"].items()}
        rows = []
        with (out / ("sync.tsv" if sync else "samples.tsv")).open("x") as stream:
            for block in ([1] if sync else range(args.blocks + 1)):
                designs = list(info["inputs"])
                for design in designs if block % 2 else reversed(designs):
                    order = schedule(block, designs.index(design), layouts, args.relational_anchor)
                    block_rows = [dict(design=design, block=block, sample="diagnostic" if sync else "formal" if block else "warmup",
                                       position=pos, layout=role, txn=txn, mib=mib)
                                  for pos, (role, txn, mib) in enumerate(order, 1)]
                    result = measure_group(raw, info, block_rows, preload, context["native"][design]["sha256"], sync, setup_cpus)
                    clock.record(stream, result)
                    rows.extend(result)
                    print(f"{design}, block {block}: all files verified", flush=True)
        if not sync:
            summary = summarize(rows)
            common.save(out / "summary.json", summary)
            report(out, context, summary)
        require(info == identity(args, workloads()), "Product, gate or workload identities changed")
        for item in [*context["probes"], context["driver"]]:
            common.fingerprint(Path(item["path"]), item["sha256"])
        context["output_sha256"] = {path.name: common.sha(path) for path in out.iterdir() if path != manifest}
    except BaseException as error:
        common.save(manifest, dict(status="FAILED", error=repr(error), **context))
        raise
    common.save(manifest, dict(status="PASS", finished_utc=datetime.now(timezone.utc).isoformat(), **context))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "timing", "sync"):
        sub = modes.add_parser(mode)
        relation = sub.add_mutually_exclusive_group()
        relation.add_argument("--no-relational", action="store_true", help="omit all four relational cells in this batch")
        relation.add_argument("--relational-anchor", action="store_true", help="include just the same-batch split/16 MiB relational control")
        if mode != "sync":
            sub.add_argument("--blocks", choices=(4, 6), type=int, default=6, help="formal blocks plus one excluded warmup (default: 6)")
        if mode != "plan":
            sub.add_argument("--gate", required=True, type=Path, help="completed candidate correctness manifest")
            sub.add_argument("--verified-sha256", required=True, help="product SHA supplied by gate owner")
            sub.add_argument("--batch", required=True)
            sub.add_argument("--released", action="store_true", required=True, help="operator explicitly released this batch and host")
    args = parser.parse_args()
    layouts = list(SELECTORS)[:2] if args.no_relational else list(SELECTORS)
    ref = workloads()
    arms = list(schedule(1, 0, layouts, args.relational_anchor))
    if args.mode == "plan":
        cells = len(arms) * len(ref["inputs"])
        print(json.dumps(dict(product=str(PRODUCT), inputs={key: ref["inputs"][key]["path"] for key in common.DESIGNS},
                              write_selectors={key: SELECTORS[key] for key in layouts}, read_selector="unset",
                              layout_txn_mib=arms, warmup_databases=cells, formal_databases=cells * args.blocks,
                              timing_databases=cells * (1+args.blocks), timing_ieda_processes=2 + cells * (1+args.blocks) * 3,
                              sync_databases=cells, sync_ieda_processes=2 + cells * 2), indent=2))
        return
    args.gate = args.gate.resolve(strict=True)
    with ExitStack() as stack:
        for name in LOCKS:
            lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cpu = ref["cpu"]
        require(cpu in os.sched_getaffinity(0), f"CPU {cpu} unavailable")
        cpus, coordinator = barrier.allocate(cpu, len(arms))
        os.sched_setaffinity(0, {coordinator})
        run(args, ref, layouts, cpus, coordinator)


if __name__ == "__main__":
    main()
