"""Render validated test10 runs; do not mix diagnostics into command medians."""
import csv
from pathlib import Path
from statistics import median
import sys


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def duration(seconds):
    return f"{seconds:.2f} s" if seconds >= 1 else f"{seconds * 1000:.3f} ms"


def timing(values, totals):
    ratios = [value / total for value, total in zip(values, totals, strict=True)]
    return f"{duration(median(values))}（{median(ratios):.2%}）"


def report(root):
    samples = table(root / "stages.tsv")
    rounds = len(samples) // 6
    series = {}
    for engine in ("native", "sqlite", "duckdb"):
        for mode in ("read", "write"):
            group = [row for row in samples if row["backend"] == engine and row["mode"] == mode]
            if [int(row["round"]) for row in group] != list(range(1, rounds + 1)):
                raise ValueError("incomplete pairs")
            series[engine, mode] = group

    def seconds(engine, mode, *columns):
        return [sum(int(row[key + "_ns"]) for key in columns) / 1e9 for row in series[engine, mode]]

    print("# ISPD 2019 test10 · 布线后 DEF 的 PK/FK 读写")
    print("\n单轮实测，不代表多轮稳定性。" if rounds == 1 else f"\n{rounds} 轮配对实测，逐轮计算比值后取中位数。")
    print("比值按同轮后端耗时 ÷ 原生文本耗时计算，百分比以同轮该后端完整命令为分母。")
    print("\n| 实现 | 读 | 读／文本 | 写 | 写／文本 | 输出文件 | 读／写进程峰值 RSS |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for engine in ("native", "sqlite", "duckdb"):
        cells, memory = [], []
        for mode in ("read", "write"):
            elapsed = seconds(engine, mode, "total")
            ratios = [value / base for value, base in zip(elapsed, seconds("native", mode, "total"), strict=True)]
            cells.extend([duration(median(elapsed)), f"{median(ratios):.2f}×"])
            memory.append(median(int(row["max_rss_kib"]) for row in series[engine, mode]) / 2**20)
        size = median(int(row["output_bytes"]) for row in series[engine, "write"]) / 1e9
        print(f"| {engine} | " + " | ".join(cells) + f" | {size:.2f} GB | {memory[0]:.2f} / {memory[1]:.2f} GiB |")
    print("\n原生读写共用一个进程。数据库写进程包括导入 DEF，读进程包括验证导出；这两项只影响 RSS，不计入命令耗时。")
    engines = ("sqlite", "duckdb")
    for mode in ("read", "write"):
        fields = {"初始化": ["init"]}
        if mode == "write":
            fields.update({"建表和建表提交": ["schema"], "开始设计事务": ["begin"]})
        fields.update({"15 类对象": ["roots"], "其中普通 Net": ["Net"], "其中 Instance": ["Instance"]})
        if mode == "write":
            fields["设计提交"] = ["commit"]
        fields["其余（含命令外层）"] = ["inside_other", "outside"]
        print(f"\n## edadb_{mode}\n\n| 阶段 | SQLite | DuckDB |\n|---|---:|---:|")
        for label, keys in fields.items():
            values = [timing(seconds(engine, mode, *keys), seconds(engine, mode, "total")) for engine in engines]
            print(f"| {label} | {' | '.join(values)} |")
        statistic = "同轮差值" if rounds == 1 else "同轮差值中位数"
        print(f"\nDuckDB − SQLite {statistic}（正数表示 DuckDB 较慢）：")
        for key in ["total", "roots", "Net", "commit" if mode == "write" else "outside"]:
            pairs = zip(seconds("duckdb", mode, key), seconds("sqlite", mode, key), strict=True)
            print(f"- {key}：{median(duck - sqlite for duck, sqlite in pairs):+.2f} s")

    if (root / "diagnostic.tsv").exists():
        rows = table(root / "diagnostic.tsv")
        print("\n## 写接口单次诊断\n\n采样估计按对象写入段分摊；非空 Flush 为直接计时。")
        for engine in engines:
            stats = {(row["kind"], row["operation"]): row for row in rows
                     if row["backend"] == engine and row["mode"] == "write"}
            total = float(stats["stage", "total"]["seconds"])
            print(f"\n### {engine}，完整写 {duration(total)}\n")
            operations = [("estimate", name) for name in ("adapter", "core", "bind")]
            operations.extend([("timer", "Flush")] if engine == "duckdb" else [("estimate", "step"), ("estimate", "reset")])
            for kind, name in operations + [("stage", "commit"), ("process", "sync")]:
                item = stats[kind, name]
                value = float(item["seconds"])
                if name == "sync":
                    print(f"- 全进程 fsync / fdatasync：{duration(value)}，不能另加到提交时间。")
                else:
                    print(f"- {name}：{timing([value], [total])}")
            if engine == "duckdb":
                flushes = [row for (kind, name), row in stats.items() if kind == "timer" and name.startswith("Flush.")]
                for row in sorted(flushes, key=lambda row: -float(row["seconds"]))[:3]:
                    print(f"- {row['operation']}：{int(row['calls']):,} 次，{duration(float(row['seconds']))}")
        writes = {(row["backend"], row["operation"]): int(row["calls"]) for row in rows
                  if row["mode"] == "write" and row["kind"] == "estimate"}
        count, cells = writes["sqlite", "step"], writes["sqlite", "bind"]
        if writes["duckdb", "bind"] != cells + 2 * count:
            raise ValueError("append/bind counts differ")
        print(f"\n写入 {count:,} 行、{cells:,} 个值。绑定或追加分摊（含 DuckDB 行首尾）：")
        for row in rows:
            if row["mode"] == "write" and row["operation"] == "bind" and row["kind"] == "estimate":
                cost = float(row["seconds"]) * 1e9 / cells
                print(f"- {row['backend']}：{cost:.1f} ns/值，约 {cost * 2.30:.0f} 个标称周期。")

    if not (root / "idb-read.tsv").exists():
        return
    split = table(root / "idb-read.tsv")
    print("\n## 读取拆分（三轮独立诊断）\n\n五类为 Row、Instance、Pin、Slot 和 Net，普通 Net 包含在五类中。")
    print("\n| 阶段 | SQLite | DuckDB |\n|---|---:|---:|")
    totals = {}
    for key in ("total", "shadow", "order", "restore", "iNetSD.shadow", "iNetSD.order", "iNetSD.restore", "buildNet", "buildBus", "log"):
        parts = []
        for engine in engines:
            group = [row for row in split if row["backend"] == engine]
            totals[engine] = [int(row["total_ns"]) / 1e9 for row in group]
            parts.append(timing([int(row[key + "_ns"]) / 1e9 for row in group], totals[engine]))
        print(f"| {key} | {' | '.join(parts)} |")
    if not (root / "chunk-read.txt").exists():
        return
    costs = [row for row in table(root / "db-read.tsv") if row["mode"] != "file"]
    (count, cells), = {(int(row["rows"]), int(row["cells"])) for row in costs}
    if min(count, cells) <= 0 or len({row["digest"] for row in costs if row["mode"] != "cursor"}) != 1:
        raise ValueError("empty replay or inconsistent digests")
    print(f"\n## 只查库、不创建 Shadow\n\n查询共 {count:,} 行、{cells:,} 个值。下列实验独立，不相加。")
    print("\n| 路径 | 耗时／同轮完整读 | ns/行 | 取值及校验增量 ns/值 |\n|---|---:|---:|---:|")
    for engine in engines:
        for mode in (["cursor", "scalar"] if engine == "sqlite" else ["cursor", "scalar", "vector"]):
            times = [float(row["read_s"]) for row in costs if row["engine"] == engine and row["mode"] == mode]
            if mode == "cursor":
                cursor = times
                cost = "—"
            else:
                cost = f"{median(value - base for value, base in zip(times, cursor, strict=True)) * 1e9 / cells:.1f}"
            print(f"| {engine} {mode} | {timing(times, totals[engine])} | {median(times) * 1e9 / count:.1f} | {cost} |")
    lines = (root / "chunk-read.txt").read_text().splitlines()
    print("\n同一 DataChunk，仅取值校验，不含查询及 Fetch：")
    for index, label in enumerate(("逐格按行", "逐格按列", "向量按行", "向量按列")):
        times = [float(line.split()[1]) for line in lines if line.startswith(f"{index} ")]
        if len(times) != 3:
            raise ValueError("incomplete chunk measurements")
        print(f"- {label}：{duration(median(times))}")


if __name__ == "__main__":
    report(Path(sys.argv[1]))
