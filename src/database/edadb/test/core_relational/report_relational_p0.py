"""Check the paired cherry13 measurements and render a report from completed rounds."""
import argparse
import csv
import json
from pathlib import Path
from statistics import median
import sys

from run_relational_p0 import HOSTS, INPUTS, MATCHED_HOSTS, NATIVE_HASH, SB_HASH, SB_INPUTS, require


def fleet_samples(source, hosts):
    expected = sorted([*SB_INPUTS.values(), *INPUTS.values()])
    rows = []
    for number, host in enumerate(hosts, 1):
        folder = source / host
        manifest = json.loads((folder / "manifest.json").read_text())
        require(manifest["host"] == host, f"wrong host: {host}")
        require(sorted(manifest["inputs"].values()) == expected, f"input mismatch: {host}")
        binaries = {Path(path).parent.name: value for path, value in manifest["binaries"].items()}
        require(set(binaries) == {"baseline", "p0", "sqlite"}, f"missing executable: {host}")
        if number == 1:
            reference = binaries
        require(binaries == reference, f"executable mismatch: {host}")
        for dataset in ("sb12", "test10"):
            path = folder / (dataset + ".tsv")
            if not path.exists():
                continue
            batch = samples(path)
            require(len(batch) == 9 and all(row["dataset"] == dataset and int(row["round"]) == number
                                           for row in batch), f"unexpected measurements: {path}")
            rows.extend(dict(host=host, **row) for row in batch)
    return rows


def samples(source):
    fleets = [hosts for hosts in (HOSTS, MATCHED_HOSTS) if (source / hosts[0] / "manifest.json").exists()]
    if fleets:
        require(len(fleets) == 1, "keep the matched and reference host collections separate")
        return fleet_samples(source, fleets[0])
    paths = [source] if source.is_file() else sorted(source.glob("*/*/verified.tsv"))
    rows = []
    for path in paths:
        with path.open() as stream:
            batch = list(csv.DictReader(stream, delimiter="\t"))
        require(batch and (source.is_file() or len(batch) == 9), f"incomplete round: {path}")
        rows.extend(batch)
    require(rows, "no verified rounds")
    return rows


def paired(rows, dataset, reference):
    rounds = []
    hosts = MATCHED_HOSTS if any(row.get("host") == MATCHED_HOSTS[0] for row in rows) else HOSTS
    group = [row for row in rows if row["dataset"] == dataset]
    for number in sorted({int(row["round"]) for row in group}):
        batch = [row for row in group if int(row["round"]) == number]
        require(1 <= number <= len(HOSTS) and len(batch) == 9, "unexpected rounds")
        indexed = {(row["engine"], row["mode"], row["file_origin"]): row for row in batch}
        require(len(indexed) == len(batch), "duplicate measurements")
        origin = "baseline" if number % 4 in (1, 2) else "p0"
        result = {}
        for row in batch:
            engine, mode, writer = row["engine"], row["mode"], row["file_origin"]
            if "host" in row:
                require(row["host"] == hosts[number - 1], "wrong host for this pair")
            require(row["def_sha256"] == reference, "unexpected DEF")
            require(int(row["total_ns"]) > 0, "missing measurement")
            if engine != "native":
                parts = ["init", "schema", "begin", "roots", "commit", "inside_other", "outside"]
                require(sum(int(row[key + "_ns"]) for key in parts) == int(row["total_ns"]), "invalid stages")
            written = indexed[writer, "write", writer]
            require(written["file_sha256"] == row["file_sha256"] and
                    written["output_bytes"] == row["output_bytes"], "changed file")
            if engine == writer:
                result[engine, mode] = row
            if mode == "read" and writer == origin:
                result[engine, "paired"] = row
        require(len(result) == 10, "missing read pair")
        rounds.append(result)
    return rounds


def report(rows):
    print("# DuckDB 有序扫描：列向量直读优化前后对照\n")
    if "host" in rows[0]:
        hosts = sorted({row["host"] for row in rows})
        print("各轮分别在 " + "、".join(hosts) + " 串行执行，cherry13 汇总。\n")
    print("每个设计目标 5 轮，只统计通过校验的整轮。时间取中位数，耗时比逐轮相除后取中位数。"
          "完整命令表使用各版本自己写出的库；同库复测只用于分析读取。")
    for dataset, title, reference in [("sb12", "Superblue12 · 布局 DEF 155.14 MB", SB_HASH),
                                      ("test10", "ISPD19 test10 · 布线 DEF 1.81 GB", NATIVE_HASH)]:
        rounds = paired(rows, dataset, reference)
        print(f"\n## {title}（{len(rounds)}/5）")
        if not rounds:
            continue

        def values(engine, mode, field="total_ns"):
            return [int(item[engine, mode][field]) for item in rounds]

        def ratio(numerators, denominators):
            return median(num / den for num, den in zip(numerators, denominators))

        print("\n| 完整命令 | 读 | 读／文本 | 写 | 写／文本 | 输出大小 | 峰值 RSS 读／写 |")
        print("|---|---:|---:|---:|---:|---:|---:|")
        for engine, label in [("native", "原生 iEDA（DEF 文本）"), ("sqlite", "SQLite（有序扫描）"),
                              ("baseline", "DuckDB（有序扫描，优化前：GetValue）"),
                              ("p0", "DuckDB（有序扫描，优化后：列向量直读）")]:
            read = values(engine, "read")
            write = values(engine, "write")
            size = median(values(engine, "write", "output_bytes"))
            display = f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.2f} MB"
            rss = [median(values(engine, op, "max_rss_kib")) / 2**20 for op in ("read", "write")]
            print(f"| {label} | {median(read)/1e9:.2f} s | {ratio(read, values('native', 'read')):.2f}× "
                  f"| {median(write)/1e9:.2f} s | {ratio(write, values('native', 'write')):.2f}× "
                  f"| {display} | {rss[0]:.2f} / {rss[1]:.2f} GiB |")

        print("\n| DuckDB 同库读取 | 优化前：GetValue | 优化后：列向量直读 | 加速比（前 ÷ 后） | 耗时降低 | 优化后更快 |")
        print("|---|---:|---:|---:|---:|---:|")
        for field, label in [("total_ns", "完整命令"), ("roots_ns", "15 类对象恢复"),
                             ("Net_ns", "其中：普通 Net"), ("Instance_ns", "其中：Instance")]:
            before = values("baseline", "paired", field)
            after = values("p0", "paired", field)
            wins = sum(old > new for old, new in zip(before, after))
            reduction = median(1 - new / old for old, new in zip(before, after))
            print(f"| {label} | {median(before)/1e9:.2f} s | {median(after)/1e9:.2f} s "
                  f"| {ratio(before, after):.3f}× | {reduction:.1%} | {wins}/{len(rounds)} |")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="single run, host collection or archived TSV")
    parser.add_argument("--tsv", action="store_true", help="write the checked samples instead of Markdown")
    args = parser.parse_args()
    data = samples(args.source)
    require(data and all(row["dataset"] in ("sb12", "test10") for row in data), "unexpected dataset")
    if args.tsv:
        for name, expected in [("sb12", SB_HASH), ("test10", NATIVE_HASH)]:
            paired(data, name, expected)
        writer = csv.DictWriter(sys.stdout, data[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    else:
        report(data)
