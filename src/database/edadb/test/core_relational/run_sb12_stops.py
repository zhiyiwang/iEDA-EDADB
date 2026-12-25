"""Paired read rounds. One fresh iEDA process per stop."""
import argparse
import csv
from hashlib import sha256
from pathlib import Path
from time import strftime

from build_sb12_probe import STOPS
from run_sb12_ablation import check_inputs, run_read
from run_sb12_methods import ENGINES, HERE, digest
from paired_dataset import (INSTANCE_SQL, INSTANCES, IO, NETS, QUERY_HASH, REFS, ROUTES,
                            ROUTE_FIELDS, SQL_DIR, TEST10)
from summarize_sb12_layers import records

CASES = ("inst0", "inst1", "inst2", "inst3", "net0", "pin0", "pin1", "net1", "net2",
         "net3", "r4", "baseline", "r5")
FULL = ("baseline", "r5", "vector")
LABELS = ("stage", "rows", "digest", "refs", "io", "pin_digest", "ordered", "load_ns",
          "sort_ns", "restore_ns")


def queries(engine):
    if TEST10:
        return (SQL_DIR / f"{engine}.sql").read_text().splitlines()
    root = SQL_DIR
    if engine == "sqlite":
        return (root / "m9/1-sqlite.sql").read_text().splitlines()
    return [line.split("\t", 2)[2] for line in (root / "queries.tsv").read_text().splitlines()]


def query_hash(lines):
    return sha256(("\n".join(lines) + "\n").encode()).hexdigest()


def executable(case):
    if case == "vector":
        return "stages-vector"
    if case in STOPS or case == "baseline":
        return case
    return "stages"


def family_stage(family, case):
    if (family == "Instance" and case.startswith("inst")) or (family == "Net" and case.startswith("net")):
        return int(case[-1])
    return 2 if family == "Net" and case.startswith("pin") else 4


def check_digests(values, family, case, stop_mode):
    verify = stop_mode == "verify"
    expected = (verify and int(values["stage"]) != 0,
                verify and family == "Net" and case not in ("net0", "pin0"))
    actual = (bool(int(values["digest"])), bool(int(values["pin_digest"])))
    if actual != expected:
        raise ValueError(f"unexpected field checksum: {stop_mode} {family} {case}")


def parse(log, engine, case, stop_mode="perf"):
    data = records(log)
    total, = [int(part[2]) * 1000 for part in data if part[:2] == ["ELAPSED_US", "db_read"]]
    roots = {part[2].split(".")[-1]: int(part[4]) for part in data
             if part[0] == "EDADB_DETAIL" and part[2].startswith("adapter.root.")}
    stages = {part[2]: int(part[4]) for part in data if part[:2] == ["EDADB_STAGE", "read"]}
    command = stages["command"]
    instance_only = case.startswith("inst")
    if (len(roots) != (8 if instance_only else 15) or not 0 < sum(roots.values()) <= stages["read"]
            or stages["init"] + stages["read"] > command or command > total):
        raise ValueError(f"incomplete root timings: {log}")
    markers = [line.split("\t") for line in log.read_text().splitlines() if line.startswith("M9_")]
    sql = [part[1] for part in markers if part[0] == "M9_SQL"]
    expected = queries(engine)
    if query_hash(expected) != QUERY_HASH[engine]:
        raise ValueError("SQL archive has changed")
    if case == "baseline":
        expected = []
    elif instance_only:
        expected = expected[:INSTANCE_SQL]
    if sql != expected:
        raise ValueError(f"iEDA/replay SQL mismatch: {log}, got {len(sql)} instead of {len(expected)}")
    vector = [list(map(int, part[1:])) for part in markers if part[0] == "M9_NETVECTOR"]
    if vector != ([[REFS] * 3] if case == "vector" else []):
        raise ValueError(f"unexpected vector counts: {log}, {vector}")
    post = {part[1]: int(part[2]) for part in markers if part[0] == "M9_POST"}
    if list(post) != (["buildNet", "buildBus", "log"] if case in ("r5", "vector") else []):
        raise ValueError(f"invalid postprocessing: {log}")
    if command + sum(post.values()) > total:
        raise ValueError(f"overlapping command and postprocessing: {log}")
    result = dict(total_ns=total, roots_ns=sum(roots.values()), command_ns=command,
                  init_ns=stages["init"], read_ns=stages["read"],
                  instance_ns=roots["Instance"], net_ns=roots.get("Net", 0),
                  sql_count=len(sql) if sql else "-", sql_sha256=query_hash(sql) if sql else "-",
                  vector_cells=sum(vector[0]) if vector else 0)
    result.update({name + "_ns": post.get(name, 0) for name in ("buildNet", "buildBus", "log")})
    if TEST10:
        routes = [tuple(map(int, part[1:])) for part in markers if part[0] == "M9_ROUTE"]
        if routes != ([] if instance_only or case == "baseline" else [ROUTES]):
            raise ValueError(f"incorrect Wire/Segment/ViaRef/virtual/Point counts: {log}, {routes}")
        result.update(zip(ROUTE_FIELDS, routes[0] if routes else ["-"] * len(ROUTES), strict=True))
    families = {}
    for label in [part for part in markers if part[0] == "M9_STOP"]:
        family = label[1]
        if label[-1] != stop_mode:
            raise ValueError(f"expected M9 {stop_mode} build: {log}, got {label[-1]}")
        values = dict(zip(LABELS, map(int, label[2:-1]), strict=True))
        instance = family == "Instance"
        stage = family_stage(family, case)
        if family in families or values["stage"] != stage or values["rows"] != (INSTANCES if instance else NETS):
            raise ValueError(f"wrong family or stop: {log}, {label}")
        if (values["refs"], values["io"]) != ((0, 0) if instance else (REFS, IO)):
            raise ValueError(f"wrong child cardinality: {log}, {label}")
        check_digests(values, family, case, stop_mode)
        if (values["ordered"], values["sort_ns"] > 0, values["restore_ns"] > 0) != (
                int(stage >= 3), stage >= 3, stage == 4):
            raise ValueError(f"wrong order or stop: {log}, {label}")
        elapsed = sum(values[field] for field in ("load_ns", "sort_ns", "restore_ns"))
        if not 0 < values["load_ns"] <= elapsed <= roots[family]:
            raise ValueError(f"wrong measurement window: {log}, {label}")
        families[family] = dict(**values, window_ns=elapsed, root_ns=roots[family], stop_mode=stop_mode)
    expected_families = [] if case == "baseline" else ["Instance"] if instance_only else ["Instance", "Net"]
    if list(families) != expected_families:
        raise ValueError(f"missing stop: {log}")
    return result, families


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "databases", "builds", "out"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--cpu", default="2")
    parser.add_argument("--stop-mode", choices=("perf", "verify"), default="perf")
    parser.add_argument("--rn-rounds", type=int, choices=(1, 5), help="Only baseline and R/N; no vector variant")
    args = parser.parse_args()
    native = check_inputs(args.source, args.databases)
    run_rounds(args, native, range(args.rn_rounds or 5))
    check_inputs(args.source, args.databases)


def run_rounds(args, native, rounds):
    args.out.mkdir()
    checksums = {}
    hashes = {}
    with (args.out / "commands.tsv").open("x") as commands, (args.out / "families.tsv").open("x") as stages:
        totals = csv.writer(commands, delimiter="\t", lineterminator="\n")
        samples = csv.writer(stages, delimiter="\t", lineterminator="\n")
        header = ["round", "backend", "case"]
        samples.writerow([*header, "family", *LABELS, "window_ns", "root_ns", "stop_mode"])
        for index in rounds:
            for engine in ENGINES if index % 2 == 0 else ENGINES[::-1]:
                variants = CASES + (("vector",) if engine == "duckdb" and not args.rn_rounds else ())
                offset = index * 3
                variants = variants[offset:] + variants[:offset]
                for case in variants if index % 2 == 0 else variants[::-1]:
                    prefix = [index + 1, engine, case]
                    directory = args.out / f"{index + 1}-{engine}-{case}"
                    binary = args.builds / f"{engine}-{executable(case)}/iEDA"
                    if binary not in hashes:
                        hashes[binary] = digest(binary)
                    print(strftime("%T"), directory.name, flush=True)
                    stop = "r5" if case in FULL else case
                    log = run_read(args, engine, case, binary, native, directory, stop)
                    result, families = parse(log, engine, case, args.stop_mode)
                    for family, values in families.items():
                        for field in ("digest", "pin_digest"):
                            value = values[field]
                            if value and checksums.setdefault((family, field), value) != value:
                                raise ValueError(f"inconsistent {family} {field}: {directory}")
                        samples.writerow([*prefix, family, *values.values()])
                    if not commands.tell():
                        totals.writerow([*header, *result, "binary_sha256", "def_sha256"])
                    totals.writerow([*prefix, *result.values(), hashes[binary], native if case in FULL else "-"])
                    commands.flush()
                    stages.flush()
                    print(f"  verified {result['total_ns'] / 1e9:.3f} s", flush=True)
    if any(digest(binary) != value for binary, value in hashes.items()):
        raise ValueError("an executable changed during the run")


if __name__ == "__main__":
    main()
