"""Ordered: same-candidate Net-only vs Net+Pin, plus verified old pin-batch Net-only.

dimensions reads the two real DEFs without launching iEDA. Only run after build
and verification owners release the host and identify the verified binary:

    python3 -B pairs.py dimensions
    python3 -B pairs.py run /path/to/iEDA /tmp/fresh-batch --verified-sha256 SHA --host-clear --publish

One warmup and all six formal permutations per design. Full time is command entry
to normal process exit (includes close, excludes LEF setup, DEF import/export).
Tcl command time and launch-to-exit are also retained, not added to full time.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
import statistics
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from core_nested.storage import Oracle
from instance_window import time_pairs as bench
from storage_block import pairs as clock

REFERENCE = HERE.parent / "pin_batch/results/formal/manifest.json"
GATE = Path("/tmp/nested-inline-check-v2/manifest.json")
RETIRED_V1 = "5290a68ce8ab49e5a84e165d124e0711298c3de28948ef0d1c54bb8e1769a99e"
SELECTORS = {"net": "iNetSD", "net_pin": "iNetSD,iPinSD", "old_net": "iNetSD"}
PIN, NET = "iPinSD", "iNetSD"


def section(text, name):
    match = re.search(rf"^{name}\s+(\d+)\s*;(.*?)^END {name}\s*$", text, re.M | re.S)
    if not match:
        raise ValueError(f"Missing DEF section {name}")
    entries = [entry.strip() for entry in match[2].split(";") if entry.strip()]
    if len(entries) != int(match[1]) or not all(entry.startswith("- ") for entry in entries):
        raise ValueError(f"Declared {name} does not match actual entries")
    return entries


def dimensions(path):
    text = path.read_text()
    instances, pins, nets = (section(text, name) for name in ("COMPONENTS", "PINS", "NETS"))
    endpoints = [match for net in nets for match in
                 re.findall(r"\(\s*(\S+)\s+([^\s)]+)\s*\)", net.partition("+")[0])]
    return dict(def_bytes=path.stat().st_size, instances=len(instances),
                filler_masters_instances=sum("__fill_" in inst.split()[2] for inst in instances),
                top_level_pins=len(pins), pin_layer_rectangles=sum(pin.count("+ LAYER ") for pin in pins),
                regular_nets=len(nets), special_nets=len(section(text, "SPECIALNETS")),
                via_definitions=len(section(text, "VIAS")),
                net_io_refs=sum(owner == "PIN" for owner, _ in endpoints),
                net_instance_refs=sum(owner != "PIN" for owner, _ in endpoints),
                regular_routing_paths=sum(len(re.findall(r"\b(?:ROUTED|NEW)\s+", net)) for net in nets))


def real_inputs(reference):
    result = {}
    for design, filename in bench.DESIGNS.items():
        path = bench.WORK / "result" / filename
        expected = reference["inputs"][design]
        result[design] = dict(bench.fingerprint(path, expected["sha256"]), **dimensions(path),
                              native_export_sha256=expected["native_export_sha256"])
    return result


def old_product(reference):
    product = reference["binaries"]["candidate"]
    gate = reference["gate"]
    gate_id = bench.fingerprint(Path(gate["path"]), gate["sha256"])
    accepted = json.loads(Path(gate["path"]).read_text())
    if accepted["status"] != "PASS" or accepted["identity"]["candidate"] != product:
        raise ValueError("Old pin-batch binary is not its verified candidate")
    build = accepted["identity"]["candidate_build"]
    return dict(binary=bench.fingerprint(Path(product["path"]), product["sha256"]), gate=gate_id,
                build=bench.fingerprint(Path(build["path"]), build["sha256"]))


def order(pair, design):
    net, both, old = SELECTORS
    orders = [(net, both, old), (both, old, net), (old, net, both),
              (old, both, net), (both, net, old), (net, old, both)]
    roles = orders[(pair - 1) % 6]
    return roles if design == "filler" else roles[::-1]


def identity(args):
    reference = json.loads(REFERENCE.read_text())
    cpu = reference["cpu"]
    if (reference["status"] != "PASS" or reference["host"] != socket.gethostname()
            or cpu not in os.sched_getaffinity(0)):
        raise ValueError("Wrong host, reference or unavailable reference CPU")
    build_path = args.binary.parent / "build.json"
    build = json.loads(build_path.read_text())
    if build["engine"] != "duckdb" or build["binary_sha256"] != args.verified_sha256:
        raise ValueError("Build manifest does not identify the verified DuckDB binary")
    binary = bench.fingerprint(args.binary, args.verified_sha256)
    if binary["sha256"] == RETIRED_V1:
        raise ValueError("Retired inline v1 failed its close/checkpoint gate; never time this product")
    build_id = bench.fingerprint(build_path)
    inputs = real_inputs(reference)
    gate = json.loads(args.gate.read_text())
    if ((gate.get("phase"), gate.get("status"), gate.get("candidate"), gate.get("candidate_build")) !=
            ("check", "PASS", binary, build_id) or gate.get("selector") != SELECTORS["net_pin"]
            or gate.get("read_mode") != "ordered"):
        raise ValueError("Inline correctness gate does not cover this binary and treatment")
    for design, source in inputs.items():
        case = gate["cases"][design]
        if (case["status"] != "PASS" or case["source"]["sha256"] != source["sha256"]
                or case["ordered_def"]["sha256"] != source["native_export_sha256"]):
            raise ValueError(f"Missing verified input and native restore for {design}")
        source["verified_pin_lists"] = case["list_stats"]
    old = old_product(reference)
    if old["binary"]["sha256"] == binary["sha256"]:
        raise ValueError("Expected a distinct verified old pin-batch-v1 product")
    return dict(host=reference["host"], cpu=cpu, binary=binary, old=old, gate=bench.fingerprint(args.gate),
                build=build_id, parent=build["parent"], core=build["core"], inputs=inputs,
                reference=bench.fingerprint(REFERENCE),
                drivers=[bench.fingerprint(Path(row["path"]), row["sha256"]) for row in reference["drivers_and_lefs"]
                         if Path(row["path"]).suffix in {".tcl", ".lef", ".tlef"}],
                cli=bench.fingerprint(Path(reference["duck_sql"]["path"]), reference["duck_sql"]["sha256"]),
                helpers=[bench.fingerprint(Path(path).resolve()) for path in
                         (__file__, clock.__file__, bench.__file__, sys.modules[Oracle.__module__].__file__)],
                selectors=SELECTORS, read_mode="ordered", requested_candidate_env={"EDADB_DUCKDB_THREADS": "1"},
                threads="engine default on open; session SET threads=1, checked in each command log",
                warmup_pairs=1, formal_pairs=6, host_clear=args.host_clear)


def product(info, design, role, folder, command, driver, verify=False):
    source = info["inputs"][design]
    db, export = folder / "design.db", folder / "verify.def"
    env = dict(bench.environment(), EDADB_STAGE_TIMING="0", PERF_MODE=command,
               INPUT_DEF=source["path"], EDADB_DB_PATH=str(db), OUTPUT_DEF=str(export))
    binary = info["old"]["binary"] if role == "old_net" else info["binary"]
    if role != "old_net":
        env["EDADB_DUCKDB_THREADS"] = "1"
    inputs = [Path(row["path"]) for row in info["drivers"] if Path(row["path"]).suffix in {".lef", ".tlef"}]
    if command == "write":
        if db.exists():
            raise FileExistsError(db)
        env["EDADB_DUCKDB_NESTED_ROOT"] = SELECTORS[role]
    else:
        inputs.append(db)
    clock.prewarm([Path(source["path"]), *inputs])
    sample = clock.execute(binary["path"], driver, folder, "verify" if verify else command,
                           env, info["cpu"], not verify)
    if not db.stat().st_size or Path(str(db) + ".wal").exists():
        raise ValueError(f"Expected a standalone, closed database: {db}")
    if verify:
        bench.fingerprint(export, source["native_export_sha256"])
    return sample


def check_files(info, design, folders):
    files = {role: folder / "design.db" for role, folder in folders.items()}
    oracle = Oracle(info["cli"]["path"], info["cpu"], **files)
    schemas = {role: oracle.schema(role) for role in files}
    physical = {}
    source = info["inputs"][design]
    for role, schema in schemas.items():
        children = {name for name in schema if name.startswith(PIN + "_")}
        pin_nested = schema[PIN].get("__edadb_children_v1", "").startswith("STRUCT(")
        if (not schema[NET].get("__edadb_children_v1", "").startswith("STRUCT(")
                or any(name.startswith(NET + "_") for name in schema)
                or pin_nested != (role == "net_pin") or len(children) != (0 if role == "net_pin" else 3)):
            raise ValueError(f"Unexpected physical Net/Pin layout: {files[role]}")
        counts = {name: int(value) for name, value in oracle.counts(role, children | {PIN, NET, "iInstSD"}).items()}
        if (counts[PIN], counts[NET], counts["iInstSD"]) != (
                source["top_level_pins"], source["regular_nets"], source["instances"]):
            raise ValueError(f"DEF and stored root counts differ: {counts}")
        segments, points, vias = json.loads(oracle.query(
            "SELECT to_json([count(*),sum(len(segment._point_list_sd)),sum(len(segment._via_ref_list_sd))]) "
            f"FROM {role}.iNetSD, unnest(__edadb_children_v1._wire_list_sd) wires(wire), "
            "unnest(wire._segment_list_sd) segments(segment)")[0])
        physical[role] = dict(db_bytes=files[role].stat().st_size, tables=len(schema), counts=counts,
                              routing=dict(segments=segments, points=points, via_refs=vias))
    comparable = [{name: {key: dtype for key, dtype in cols.items() if (name, key) != (PIN, "__edadb_children_v1")}
                   for name, cols in schema.items() if not name.startswith(PIN + "_")} for schema in schemas.values()]
    if (any(schema != comparable[0] for schema in comparable[1:]) or schemas["net"] != schemas["old_net"]
            or any(item["routing"] != physical["net"]["routing"] for item in physical.values())):
        raise ValueError("Unexpected schema or Net routing difference")
    return physical


def measure(out, info):
    driver = out / "completion.tcl"
    driver.write_text(clock.completion_driver(bench.TCL.read_text()))
    formal = {}
    with (out / "samples.tsv").open("x") as raw, (out / "pairs.tsv").open("x") as pairs:
        for pair in range(info["formal_pairs"] + 1):
            for design in info["inputs"]:
                roles = order(pair, design)
                folders = {role: out / f"{design}-{pair}-{role}" for role in roles}
                for folder in folders.values():
                    folder.mkdir()
                measurements = {}
                for command in bench.COMMANDS:
                    for pos, role in enumerate(roles, 1):
                        value = product(info, design, role, folders[role], command, driver)
                        measurements[command, role] = value
                        clock.record(raw, [dict(design=design, pair=pair, sample="formal" if pair else "warmup",
                                                position=pos, role=role, command=command, **value)])
                for role in roles:
                    product(info, design, role, folders[role], "read", bench.TCL, verify=True)
                physical = check_files(info, design, folders)
                bench.save(out / f"{design}-{pair}-layout.json", physical)
                for command in bench.COMMANDS:
                    for metric in ("release_to_exit_ms", "tcl_ms"):
                        net, both, old = (measurements[command, role][metric] for role in SELECTORS)
                        row = dict(design=design, pair=pair, sample="formal" if pair else "warmup",
                                   order="/".join(roles), command=command, metric=metric, net_ms=net,
                                   net_pin_ms=both, old_net_ms=old, net_pin_minus_net_ms=both-net,
                                   net_pin_over_net=both/net,
                                   net_minus_old_ms=net-old if metric == "release_to_exit_ms" else None,
                                   net_over_old=net/old if metric == "release_to_exit_ms" else None)
                        clock.record(pairs, [row])
                        if pair:
                            formal.setdefault((design, command, metric), []).append(row)
                print(f"{design} block {pair}: {'/'.join(roles)}, all layouts and native DEF verified", flush=True)
    return [dict(design=design, command=command, metric=metric, formal_pairs=len(rows),
                 net_pin_faster=sum(row["net_pin_ms"] < row["net_ms"] for row in rows),
                 net_faster_than_old=(sum(row["net_ms"] < row["old_net_ms"] for row in rows)
                                      if metric == "release_to_exit_ms" else None),
                 **{f"median_{key}": statistics.median(row[key] for row in rows)
                    for key in ("net_ms", "net_pin_ms", "old_net_ms", "net_pin_minus_net_ms", "net_pin_over_net",
                                "net_minus_old_ms", "net_over_old") if rows[0][key] is not None})
            for (design, command, metric), rows in formal.items()]


def report(out, info, summary):
    lines = ["# Ordered full-product comparison", "",
             f"Raw run directory: `{out}`; host `{info['host']}`, CPU {info['cpu']}.",
             "The primary contrast changes only the selector on the same candidate executable. "
             "The secondary old-to-new Net-only contrast measures the whole product change, not just traversal. "
             "V2 closes the file inside the adapter write command; the old product closes it at process exit. "
             "Only release-to-exit is compared across binaries. DuckDB opens with engine defaults; "
             "session SET threads=1 is verified, not a one-thread startup. No historical times enter either contrast.", "",
             f"- Candidate: `{info['binary']['path']}` (`{info['binary']['sha256']}`).",
             f"- Old pin-batch-v1: `{info['old']['binary']['path']}` (`{info['old']['binary']['sha256']}`).",
             "- See candidate-build.json and old-build.json for source snapshots, revisions and build commands; "
             "manifest.json pins the acceptance evidence, drivers, input and output hashes.", "",
             "## Actual workloads", "",
             "| Design | DEF bytes | Instances (filler masters) | IO pins | Ports/shapes/rectangles | Nets | "
             "Regular segments/points/via refs |", "|---|---:|---:|---:|---:|---:|---:|"]
    for design, src in info["inputs"].items():
        layout = json.loads((out / f"{design}-0-layout.json").read_text())["net"]
        children = sorted((key for key in layout["counts"] if key.startswith(PIN + "_")), key=len)
        levels = "/".join(str(layout["counts"][key]) for key in children)
        routing = "/".join(str(layout["routing"][key]) for key in ("segments", "points", "via_refs"))
        lines.append(f"| {design} | {src['def_bytes']} | {src['instances']} ({src['filler_masters_instances']}) "
                     f"| {src['top_level_pins']} | {levels} | {src['regular_nets']} | {routing} |")
    lines += ["", "These are two snapshots of the same GCD design, not two independent Pin scales. "
              "The physical child counts refer to top-level IO pins, not ordinary Net-to-instance pin references.",
              "", "## Formal medians", "",
              "One excluded warmup triple; six serial triples per design covering all role permutations. "
              "For each triple, all writes then all reads in the same order; each restore uses its own fresh DB. "
              "A separate untimed restore checks the native DEF hash of every file. Inputs are prewarmed.",
              "Full = immediately before command release to normal process exit, including database close; "
              "excludes LEF setup, DEF import and DEF export. Tcl = synchronous command only. "
              "These clocks observe the same operation and are not summed.", "",
              "| Design | Clock | Command | Old Net ms | New Net ms | New Net+Pin ms | "
              "Paired (Net+Pin)/Net | Faster / 6 | Paired new/old Net | Faster / 6 |",
              "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for row in summary:
        secondary = (f"{row['median_net_over_old']:.4f} | {row['net_faster_than_old']}"
                     if row["metric"] == "release_to_exit_ms" else "n/a | n/a")
        lines.append("| {design} | {metric} | {command} | {median_old_net_ms:.3f} | {median_net_ms:.3f} | "
                     "{median_net_pin_ms:.3f} | {median_net_pin_over_net:.4f} | {net_pin_faster} | "
                     "{secondary} |".format(**row, secondary=secondary))
    lines += ["", "Ratios are medians of within-triple ratios; below 1 means the numerator took less time. "
              "Win counts describe these six blocks, not statistical significance. "
              "pairs.tsv contains every raw three-way time, order, signed difference and ratio, including warmups. "
              "samples.tsv retains both clocks, launch-to-exit and peak RSS for each process.", "",
              "Reproduce in a fresh directory after verification and builds clear:", "",
              "```bash", f"python3 -B src/database/edadb/test/nested_inline/pairs.py run {info['binary']['path']} "
              f"/tmp/NEW_BATCH --gate {info['gate']['path']} --verified-sha256 {info['binary']['sha256']} "
              "--host-clear --publish", "```"]
    (out / "report.md").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("dimensions", help="verify and inspect real DEF inputs only; never starts a product")
    run = modes.add_parser("run")
    run.add_argument("binary", type=Path)
    run.add_argument("out", type=Path, help="new raw output directory")
    run.add_argument("--gate", type=Path, default=GATE, help="matching inline product check PASS manifest")
    run.add_argument("--verified-sha256", required=True, help="exact product SHA from completed verification")
    run.add_argument("--host-clear", required=True, action="store_true",
                     help="operator confirms other verification and compiles are finished")
    run.add_argument("--publish", action="store_true", help="archive compact PASS evidence under results/formal/")
    args = parser.parse_args()
    if args.mode == "dimensions":
        print(json.dumps(real_inputs(json.loads(REFERENCE.read_text())), indent=2))
        return
    args.binary = args.binary.resolve(strict=True)
    out = args.out.resolve()
    archive = HERE / "results/formal" / out.name
    if args.publish and archive.exists():
        parser.error(f"Refusing to overwrite {archive}")
    with ExitStack() as stack:
        for name in ("pin-batch", "net-window-pairs"):
            lock = stack.enter_context(Path(f"/tmp/{name}.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = identity(args)
        os.sched_setaffinity(0, {info["cpu"]})
        out.mkdir(parents=True, exist_ok=False)
        manifest = out / "manifest.json"
        invocation = dict(raw_directory=str(out), started_utc=datetime.now(timezone.utc).isoformat(), argv=sys.argv)
        bench.save(manifest, dict(status="RUNNING", **invocation, **info))
        try:
            summary = measure(out, info)
            bench.save(out / "summary.json", summary)
            if info != identity(args):
                raise ValueError("Inputs, executable or harness changed during timing")
            for name, build in (("candidate", info["build"]), ("old", info["old"]["build"])):
                dest = out / f"{name}-build.json"
                shutil.copyfile(build["path"], dest)
                bench.fingerprint(dest, build["sha256"])
            report(out, info, summary)
            hashes = {file.name: bench.sha(file) for file in sorted(out.iterdir())
                      if file.is_file() and file != manifest}
        except BaseException as error:
            bench.save(manifest, dict(status="FAILED", error=str(error), **invocation, **info))
            raise
        bench.save(manifest, dict(status="PASS", finished_utc=datetime.now(timezone.utc).isoformat(),
                                 output_sha256=hashes, **invocation, **info))
        if args.publish:
            archive.mkdir(parents=True)
            for name in (*hashes, "manifest.json"):
                shutil.copyfile(out / name, archive / name)


if __name__ == "__main__":
    main()
