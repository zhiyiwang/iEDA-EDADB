"""Summarize GB capacity trials from their small receipts, never from projections."""
import argparse
import contextlib
import csv
import fcntl
import json
import math
import os
import sys
import time
from pathlib import Path
from statistics import median


ROLES = {"native": "原生 DEF", "auto": "DuckDB 嵌套/自动", "no_fsst": "DuckDB 嵌套/排除 FSST", "sqlite": "SQLite PK/FK"}
SIZES = (0.01, 0.1, 1, 10, 20)


def archived_10mb(config):
    folder = Path(__file__).resolve().parent / "evidence" / "scaled-routed" / config["host"]
    meta = json.loads((folder / "manifest.json").read_text())
    if not set(config["binaries"]) <= set(meta["files"].values()):
        raise ValueError("10 MB binary mismatch")
    with (folder / "checks.tsv").open() as stream:
        checks = {int(row["block"]): row for row in csv.DictReader(stream, delimiter="\t")}
    with (folder / "samples.tsv").open() as stream:
        samples = [row for row in csv.DictReader(stream, delimiter="\t") if row["stage"] == "diagnostic"]
    fixture = dict(meta["fixture"]["counts"], bytes=meta["fixture"]["bytes"], sha256=meta["fixture"]["input_sha256"])
    fixture.update(instances=fixture["COMPONENTS"], nets=fixture["NETS"], pins=fixture["PINS"])
    rows = {}
    for role in ROLES:
        metrics = {}
        for op in ("read", "write"):
            group = [row for row in samples if row["role"] == role and row["op"] == op]
            if sorted(int(row["block"]) for row in group) != [5, 6, 7] or any(checks[int(row["block"])]["oracle"] != meta["oracle"] for row in group):
                raise ValueError("10 MB diagnostic round/oracle mismatch")
            metrics[op] = {key: median(float(row[key]) for row in group) if all(row[key] for row in group) else None
                           for key in ("command_ms", "init_ms", "create_ms", "data_ms", "schema_commit_ms", "data_commit_ms")}
        size_column = ("def" if role == "native" else role) + "_bytes"
        peaks = [max(int(row["peak_kib"]) for row in samples if row["role"] == role and int(row["block"]) == block) for block in (5, 6, 7)]
        rows[0.01, role] = dict(status="verified", metrics=metrics, counts=meta["fixture"]["counts"], export_sha=meta["oracle"],
                                output_bytes=median(int(checks[block][size_column]) for block in (5, 6, 7)), peak_bytes=1024*median(peaks))
    return fixture, rows


def seconds(value):
    return "—" if value is None else f"{value / 1000:.3f}"


def publish_finished(table):
    path = table.with_name("completed.md")
    headings = set(path.read_text().splitlines()) if path.exists() else set()
    with table.open() as stream:
        samples = list(csv.DictReader(stream, delimiter="\t"))
    hosts = ("cherry13", "pomelo")
    for size in SIZES:
        label = f"{round(size * 1000)} MB" if size < 1 else f"{size} GB"
        heading = "## " + label
        if heading in headings:
            continue
        group = {(row["机器"], row["路线"]): row for row in samples if float(row["输入GB_十进制"]) == size}
        if set(group) != {(host, role) for host in hosts for role in ROLES.values()}:
            continue
        lines = [heading, "", "双机 8/8 已验证。单位：秒；数据库只计对象操作，原生 DEF 计对应读写命令。",
                 "每条路线取 3 轮诊断中位数。" if size == 0.01 else "每条路线为 1 次整库样本。",
                 "", "|实现|cherry13 读|cherry13 写|pomelo 读|pomelo 写|", "|---|---:|---:|---:|---:|"]
        for role in ROLES.values():
            cells = [f"{float(group[host, role][col]):.3f}" for host in hosts for col in ("读对象或DEF读_秒", "写对象或DEF写_秒")]
            lines.append("|" + "|".join((role, *cells)) + "|")
        with path.open("a") as stream:
            if stream.tell():
                stream.write("\n")
            stream.write("\n".join(lines) + "\n")


def report(folders, sheet=None, matrix=None):
    configs = [json.loads((folder / "config.json").read_text()) for folder in folders]
    for config in configs[1:]:
        for key in ("binaries", "library", "codec", "driver", "fixtures"):
            if config[key] != configs[0][key]:
                raise ValueError(f"cross-host mismatch: {key}")
    oracles = {}
    input_hashes = {}
    if matrix is not None:
        matrix.writerow(("机器", "单设计GB", "已验收路线", "物理内存GiB", "输入字节_实际或规划", "状态", "输入SHA256_生成后"))
    if sheet is not None:
        sheet.writerow(("机器", "输入GB_十进制", "输入DEF_字节", "路线", "已验证样本数", "读对象或DEF读_秒",
                        "读耗时比_原生DEF等于1", "写对象或DEF写_秒", "写耗时比_原生DEF等于1",
                        "完整读命令_秒", "完整写命令_秒", "读初始化_秒", "写初始化_秒", "建表不含提交_秒",
                        "建表提交_秒", "数据或整库提交_秒", "输出文件_字节", "进程峰值_GiB", "输入SHA256", "原生规范化导出SHA256"))
    print("单位秒，仅报通过原生导出校验的路线。10 MB 复用历史分阶段诊断的 3 轮中位数；其余档为单次完整设计样本。")
    print()
    print("|机器|GB|路线|读命令|写命令|读初始化|读对象或 DEF 读|写初始化|建表|建表提交|写对象或 DEF 写|数据或整库提交|进程峰值 GiB|")
    print("|---|---:|---|" + "---:|" * 10)
    missing = []
    for folder, config in zip(folders, configs):
        small, rows = archived_10mb(config)
        for receipt in ("trials.jsonl", "capacity.jsonl", "followup.jsonl"):
            path = folder / receipt
            if path.is_file():
                for line in path.read_text().splitlines():
                    row = json.loads(line)
                    if row["host"] != config["host"]:
                        raise ValueError(f"wrong host: {path}")
                    rows[row["scale"], row["role"]] = row
        state_path = folder / "followup-state.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else None
        latest_path = folder / "active-phase.json"
        latest = json.loads(latest_path.read_text()) if latest_path.exists() else {}
        fixtures = {"0.01": small, **config["fixtures"], **(state or {}).get("layouts", {})}
        for scale in SIZES:
            fixture = fixtures.get(str(scale), {"bytes": int(scale*10**9)})
            if "sha256" in fixture and input_hashes.setdefault(scale, fixture["sha256"]) != fixture["sha256"]:
                raise ValueError(f"cross-host DEF mismatch at {scale} GB")
            native = rows.get((scale, "native"), {})
            if matrix is not None and state:
                labels = []
                confirmed = 0
                for role, name in ROLES.items():
                    rec = rows.get((scale, role), {})
                    if rec.get("status") == "verified":
                        confirmed += 1
                        continue
                    live = latest.get(str(scale) + "/" + role, {})
                    if time.time() - live.get("mtime", 0) < 240:
                        detail = f"{live['phase']} 进程 {live['seconds']}s，RSS {live['rss'] / 2**30:.1f} GiB（含准备/校验）"
                    elif rec.get("status") == "failed":
                        detail = rec.get("reason", "失败")
                    elif rec.get("status") == "not_run" and state["phase"] == "complete":
                        detail = rec.get("reason", "未运行")
                    else:
                        detail = "等待最终回执"
                    labels.append(name + "：" + detail)
                matrix.writerow((config["host"], scale, f"{confirmed}/4", round(state["physical_bytes"] / 2**30, 2),
                                 fixture["bytes"], "；".join(labels) if labels else "完整通过", fixture.get("sha256", "")))
            for role, name in ROLES.items():
                row = rows.get((scale, role), {})
                if row.get("status") != "verified":
                    status = row.get("status", "无完成记录")
                    if scale == 10 and status == "not_run" and not row.get("capacity_probe"):
                        status = "首轮未运行，容量复测尚无最终回执"
                    missing.append((config["host"], scale, name, status, row.get("reason", "")))
                    continue
                counts = dict(COMPONENTS=fixture["instances"], NETS=fixture["nets"], PINS=fixture["pins"], SPECIALNETS=2)
                if (native.get("status") != "verified" or row["export_sha"] != native["export_sha"]
                        or row["export_sha"] != oracles.setdefault(scale, native["export_sha"]) or row["counts"] != counts):
                    raise ValueError(f"canonical export or object count mismatch: {folder}, {scale}, {role}")
                read, write = (row["metrics"][op] for op in ("read", "write"))
                data = "command_ms" if role == "native" else "data_ms"
                times = (read["command_ms"], write["command_ms"], read["init_ms"], read[data], write["init_ms"],
                         write["create_ms"], write["schema_commit_ms"] if role == "sqlite" else None,
                         write[data], write["data_commit_ms"])
                print("|" + "|".join((config["host"], str(scale), name, *map(seconds, times), f"{row['peak_bytes'] / 2**30:.2f}")) + "|")
                if sheet is not None:
                    baseline = native["metrics"]
                    stages = (read["init_ms"], write["init_ms"], write["create_ms"], times[6], write["data_commit_ms"])
                    sheet.writerow((config["host"], scale, fixture["bytes"], name, 3 if scale == 0.01 else 1, round(read[data] / 1000, 9),
                                    round(read[data] / baseline["read"]["command_ms"], 6), round(write[data] / 1000, 9),
                                    round(write[data] / baseline["write"]["command_ms"], 6), round(read["command_ms"] / 1000, 9),
                                    round(write["command_ms"] / 1000, 6), *(None if ms is None else round(ms / 1000, 9) for ms in stages),
                                    row["output_bytes"], round(row["peak_bytes"] / 2**30, 3), fixture["sha256"], row["export_sha"]))
    if missing:
        print("\n未计入上表：")
        for host, scale, name, status, reason in missing:
            print(f"- {host} / {scale} GB / {name}：{status} {reason}".rstrip())


def capacity_speedups(folder, size):
    config = json.loads((folder / "capacity-config.json").read_text())
    fixture = config["fixtures"][str(size)]
    counts = dict(COMPONENTS=fixture["instances"], NETS=fixture["nets"], PINS=fixture["pins"], SPECIALNETS=2)
    path = folder / "capacity.jsonl"
    records = {}
    if path.is_file():
        for line in path.read_text().splitlines(keepends=True):
            if not line.endswith("\n"):
                continue
            row = json.loads(line)
            if row["scale"] == size:
                if row["host"] != config["host"] or row["role"] in records:
                    raise ValueError("mixed or duplicate capacity receipt")
                records[row["role"]] = row
    native = records.get("native", {})
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(("机器", "输入GB", "路线", "回执", "读秒", "写秒", "读加速比_文本除以本路线", "写加速比_文本除以本路线"))
    for role, label in ROLES.items():
        row = records.get(role, {})
        fields = (config["host"], size, label, row.get("status", "无回执"))
        if row.get("status") != "verified":
            writer.writerow((*fields, None, None, None, None))
            continue
        if (native.get("status") != "verified" or not native["export_sha"] or
                row["export_sha"] != native["export_sha"] or row["counts"] != counts):
            raise ValueError(f"missing or mismatched native oracle: {role}")
        metric = "command_ms" if role == "native" else "data_ms"
        elapsed = [row["metrics"][op][metric] for op in ("read", "write")]
        baseline = [native["metrics"][op]["command_ms"] for op in ("read", "write")]
        if not all(value > 0 and math.isfinite(value) for value in elapsed + baseline):
            raise ValueError(f"invalid timing: {role}")
        writer.writerow((*fields, *(f"{value/1000:.3f}" for value in elapsed),
                         *(f"{ref/value:.4f}" for ref, value in zip(baseline, elapsed))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--archive", type=Path, help="Archive only small receipts and the table; never copy generated designs")
    modes.add_argument("--capacity-speedups", type=int, metavar="GB", help="Compare verified rows from one isolated capacity run against its own native DEF")
    args = parser.parse_args()
    if args.capacity_speedups is not None:
        if len(args.folders) != 1:
            parser.error("capacity speedups require exactly one run directory")
        capacity_speedups(args.folders[0], args.capacity_speedups)
    elif args.archive is None:
        report(args.folders)
    else:
        args.archive.mkdir(parents=True, exist_ok=True)
        lock = os.open(args.archive, os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX)
        snapshots = []
        for source in args.folders:
            host = json.loads((source / "config.json").read_text())["host"]
            if Path(host).name != host or host in ("", ".", ".."):
                parser.error("invalid host in receipt")
            target = args.archive / host
            target.mkdir(exist_ok=True)
            for name in ("config.json", "trials.jsonl", "capacity.jsonl", "followup.jsonl", "followup-state.json"):
                if (source / name).exists():
                    (target / name).with_suffix(".pending").write_bytes((source / name).read_bytes())
                    (target / name).with_suffix(".pending").replace(target / name)
            active = {}
            for log in source.glob("*b-*/monitor.jsonl"):
                tokens = log.parent.name.split("-")
                last = log.read_text().splitlines()
                if last and last[-1].endswith("}"):
                    scale_key = "0.1" if tokens[0] == "100mb" else tokens[0][:-2]
                    key = scale_key + "/" + tokens[-1]
                    entry = dict(json.loads(last[-1]), mtime=log.stat().st_mtime)
                    if entry["mtime"] > active.get(key, {}).get("mtime", 0):
                        active[key] = entry
            if active:
                (target / "active-phase.json").write_text(json.dumps(active, sort_keys=True) + "\n")
            snapshots.append(target)
        output = args.archive / "comparison.md"
        table = args.archive / "results.tsv"
        matrix = args.archive / "capacity-matrix.tsv"
        with output.with_suffix(".pending").open("w") as stream, contextlib.redirect_stdout(stream), \
                table.with_suffix(".tsv.pending").open("w", newline="") as data, \
                matrix.with_suffix(".tsv.pending").open("w", newline="") as status:
            report(snapshots, csv.writer(data, delimiter="\t", lineterminator="\n"), csv.writer(status, delimiter="\t", lineterminator="\n"))
        table.with_suffix(".tsv.pending").replace(table)
        output.with_suffix(".pending").replace(output)
        matrix.with_suffix(".tsv.pending").replace(matrix)
        publish_finished(table)
