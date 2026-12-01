"""Audit physical nesting and all logical paths, then recompute whole-design paired comparisons."""
import csv
import json
from pathlib import Path
from statistics import median
import sys

from macro_check import check, cross
from check_catalog import edges, expand
from macro_bench import DIAGNOSTIC, FORMAL, ROLES
from core_nested import storage


def load(path):
    return json.loads(path.read_bytes())


def audit(root):
    timing = root / "timing"
    manifest = load(timing / "manifest.json")
    cross.require(manifest["status"] == "PASS", "not a complete timing batch")
    for name, digest in manifest["hashes"].items():
        cross.common.fingerprint(timing / name, digest)
    coverage = root / "coverage"
    gate = load(coverage / "gate.json")
    cross.common.fingerprint(coverage / "gate.json", manifest["gate"]["sha256"])
    raw = Path(manifest["raw"])
    ref = cross.bench.workloads()
    cli = ref["cli"]["path"]
    cpu = manifest["timing_cpu"]
    children = edges()
    paths = set(children) | storage.NET_CHILDREN
    index = cross.HERE.parent / "ordered_paths/coverage.tsv"
    with index.open() as stream:
        cross.require(paths == {row["physical_path"] for row in csv.DictReader(stream, delimiter="\t")} and
                      len(paths) == 26, "not the full DEF path inventory")
    verified = {}
    for design in gate["fixtures"]:
        case = load(coverage / (design + ".json"))
        counts = dict(case["counts"])
        counts.update({name: case["counts_and_except_all"][name][1] for name in children})
        oracle = storage.Oracle(cli, cpu, nest=Path(gate["raw"])/design/"candidate.db")
        sql = [f"SELECT '{name}', count(*) FROM ({storage.unpack(name, ['__edadb_vec_idx'])})"
               for name in sorted(storage.NET_CHILDREN)]
        for line in oracle.query("SELECT concat_ws(chr(9),a,b) FROM (" + " UNION ALL ".join(sql) + ") q(a,b)"):
            key, value = line.split("\t")
            counts[key] = int(value)
        cross.require(set(counts) == set(check.ROOTS) | paths, f"missing {design} paths")
        verified[design] = counts
    diffs = {}
    for design in cross.common.DESIGNS:
        oracle = storage.Oracle(cli, cpu, nest=raw / f"1-{design}-all/design.db",
                                rel=raw / f"1-{design}-rel/design.db")
        schema = oracle.schema("rel")
        comparisons = {}
        for name, columns in schema.items():
            if name in check.ROOTS:
                nested = storage.scan("nest", name, columns)
            elif name in storage.NET_CHILDREN:
                nested = storage.unpack(name, columns)
            else:
                nested = expand(name, columns, schema, children)[0].replace("candidate.", "nest.", 1)
            comparisons[name] = (storage.scan("rel", name, columns), nested)
        diffs[design] = oracle.differences(comparisons)
        cross.require(set(diffs[design]) == set(verified[design]) and
                      all(counts == [verified[design][name]] * 2 + [0, 0]
                          for name, counts in diffs[design].items()), f"logical rows differ: {design}")
    with (root / "coverage.tsv").open("x") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("kind", "path", "filler_rows", "routed_rows", "nonempty_fixture"))
        for name in sorted(verified["filler"]):
            cases = [design for design in sorted(verified) if verified[design][name]]
            writer.writerow(("root" if name in check.ROOTS else "child", name, verified["filler"][name],
                             verified["routed_irt"][name], ",".join(cases)))
    with (timing / "samples.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    windows = sorted((int(row["release_ns"]), int(row["exit_ns"])) for row in rows)
    cross.require(all(start < end for start, end in windows) and
                  all(left[1] <= right[0] for left, right in zip(windows, windows[1:])), "overlapping timings")
    metrics = {}
    for design in cross.common.DESIGNS:
        for op in ("read", "write"):
            for kind, field, count in (("formal", "command_ms", FORMAL), ("diagnostic", "data_ms", DIAGNOSTIC)):
                selected = {role: sorted((int(row["block"]),float(row[field])) for row in rows if
                            (row["fixture"], row["command"], row["role"], row["sample"]) == (design, op, role, kind))
                            for role in ROLES if kind == "formal" or role != "native"}
                blocks = list(range(1, FORMAL + 1)) if kind == "formal" else list(range(FORMAL + 1, FORMAL + count + 1))
                cross.require(all([idx for idx, _ in pairs] == blocks for pairs in selected.values()), "unpaired timings")
                metrics[f"{design}/{op}/{kind}"] = {
                    role: dict(ms=median(value for _, value in pairs),
                               nested_over=median(new[1]/old[1] for new, old in zip(selected["all"], pairs)),
                               nested_wins=sum(new[1]<old[1] for new, old in zip(selected["all"], pairs)))
                    for role, pairs in selected.items()}
    cross.common.save(root / "audit.json", dict(all_logical_rows=diffs, paired=metrics, sample_count=len(rows),
                      nonempty={key: sum(any(counts[name] for counts in verified.values()) for name in names)
                                for key,names in (("roots",check.ROOTS),("paths",paths))}))


if __name__ == "__main__":
    audit(Path(sys.argv[1]).resolve())
