"""Serial full-design test10 reads, resumable per verified process."""
import argparse
import csv
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import socket
from statistics import median
import subprocess
import tempfile
import threading
import time

from run_cherry13_serial import atomic, git, heartbeat, rotate, space
from run_relational_p0 import COLUMNS, INPUTS, NATIVE_HASH, check_def, digest, measure, require

HERE = Path(__file__).resolve().parent
DOC = "ispd19-test10-layers.md"
MARKER = "**本批尚未完成。** 五轮校验通过后在此更新结果，当前进度见文末运行目录。"
ROUNDS = 5
TITLES = {"sqlite": "SQLite", "duckdb": "DuckDB"}
SHARED = ("p7", "p8", "p9", "p10", "p12", "p11", "p13")
STEPS = {"sqlite": ("base", "p6", "p71", "p72", *SHARED),
         "duckdb": ("base", "p0", "p1", "p2", "p3", "p4", "p5", "p5b", *SHARED)}
EXPERIMENTS = {"p4": "p3", "p5": "p3", "p5b": "p3", "p11": "p9", "p13": "p9"}
DETAIL = {"base": "Ordered 基线", "p0": "直接取扁平列", "p1": "直接比较父键",
          "p2": "复用祖先键", "p3": "连续下标免哈希", "p4": "缓存列类型",
          "p5": "预留两个指针位置并尾插", "p5b": "仅尾插", "p6": "Point 仅按父键分组",
          "p71": "直接比较父键", "p72": "复用祖先键", "p7": "目标槽或位图查重",
          "p8": "转交普通 Point 向量", "p9": "减少叶子组内排序", "p10": "复用外键列号",
          "p11": "子游标耗尽且目标为空时提前返回", "p12": "复用层与过孔定义", "p13": "延迟创建暂存映射"}
LABEL = {"base": "基线", "p71": "P7.1", "p72": "P7.2", "p7": "P7.3", "p5b": "P5b"}
FILES = ("samples.tsv", "manifest.json", "summary.md")


def label(stage):
    return LABEL.get(stage, stage.upper())


def schedule():
    variants = [(engine, stage) for engine, stages in STEPS.items() for stage in stages]
    variants.insert(0, ("native", "def"))
    for number in range(1, ROUNDS + 1):
        order = rotate(variants, (number - 1) * 5)
        for engine, stage in (order if number % 2 else reversed(order)):
            yield number, engine, stage


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def prepare(root, binaries):
    require(not (root / "manifest.json").exists(), "already prepared")
    require(root.name.isascii() and re.fullmatch("[A-Za-z0-9_-]+", root.name), "unexpected directory name")
    branch = "perf/relational-v3"
    core = HERE / "../../core"
    for project in (HERE, core):
        require(git(project, "branch", "--show-current") == branch, "wrong branch")
    require((HERE / DOC).read_text().count(MARKER) == 1, "missing report marker")
    shutil.copy2(HERE / DOC, root / DOC)
    archive = HERE / "results/relational-read"
    checks = json.loads((archive / "p9-p13/checks.json").read_text())
    for name, expected in checks["sha256"].items():
        require(digest(HERE.parents[4] / name) == expected, f"source changed: {name}")
    expected = {"input/" + name: checksum for name, checksum in INPUTS.items()}
    expected["input/native.def"] = NATIVE_HASH
    for line in (HERE / "results/relational-p0/inputs.sha256").read_text().splitlines():
        checksum, name = line.split()
        if name.startswith("lib/"):
            expected[name] = checksum
        if name == "baseline/iEDA":
            expected["bin/duckdb-base"] = checksum
    for record in rows(archive / "versions.tsv"):
        if record["iEDA_sha256"] != "-":
            expected["bin/duckdb-" + record["stage"]] = record["iEDA_sha256"]
    for record in rows(archive / "p6-p8/versions.tsv"):
        stage = record["stage"]
        if stage == "before":
            stage = "base" if record["backend"] == "sqlite" else "p3"
        if record["iEDA"] != "-":
            expected["bin/" + record["backend"] + "-" + stage] = record["iEDA"]
    for engine in TITLES:
        expected[f"input/{engine}.db"] = rows(archive / f"p9-p13/full-{engine}.tsv")[0]["db_sha256"]
        expected["bin/" + engine + "-p12"] = checks["binaries"][engine]
    for engine, stages in STEPS.items():
        for stage in stages:
            name = f"bin/{engine}-{stage}"
            target = root / name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(binaries / target.name / "iEDA", target)
            expected.setdefault(name, digest(target))
    for name in ("run_test10_reads.py", "run_cherry13_serial.py", "run_relational_p0.py",
                 "run_test10_layers.py", "summarize_sb12_layers.py", "summarize_superblue12.py",
                 "physical_roundtrip.tcl"):
        (root / "code").mkdir(exist_ok=True)
        shutil.copy2(HERE / name, root / "code" / name)
        expected["code/" + name] = digest(HERE / name)
    require(len({checksum for name, checksum in expected.items() if name.startswith("bin/")})
            == sum(map(len, STEPS.values())), "duplicate executable")
    manifest = dict(host="cherry13", source=str(HERE), checkout=git(HERE, "rev-parse", "HEAD"),
                    core=git(core, "rev-parse", "HEAD"), branch=branch, doc_sha256=digest(root / DOC),
                    sha256=expected, kernel=os.uname().release, cpu=2, duckdb_threads=1,
                    created=time.strftime("%F %T %z"), rounds=ROUNDS, order=list(schedule()))
    atomic(root / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    atomic(root / "status", "READY\n")


def configure(root, manifest):
    for key in list(os.environ):
        if key.startswith(("IEDA_", "EDADB_", "NET_WRITE_")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(SOURCE=str(root / "input"), EDADB_BENCH_COMBINED_LEF="1",
                      EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="1",
                      LC_ALL="C", IEDA_EDADB_READ_MODE="ordered", LD_LIBRARY_PATH=str(root / "lib"))
    os.sched_setaffinity(0, {manifest["cpu"]})
    space(root, 36)
    for name, expected in manifest["sha256"].items():
        require(digest(root / name) == expected, f"input changed: {name}")
        if name.startswith("bin/"):
            libs = subprocess.check_output(["ldd", root / name], text=True)
            library = "libduckdb.so" if "duckdb" in name else "libsqlite3.so.0"
            require("not found" not in libs and str(root / "lib" / library) in libs, name)
    require(manifest["order"] == list(map(list, schedule())), "schedule changed")


def verify_db(root, engine, expected):
    path = root / "input" / (engine + ".db")
    require(not any(Path(str(path) + suffix).exists() for suffix in (".wal", "-wal", "-journal", "-shm")),
            f"database has a sidecar: {path}")
    require(digest(path) == expected, f"database changed: {path}")


def execute(root, manifest, number, engine, stage):
    name = engine + "-" + stage
    native = engine == "native"
    program = "bin/" + ("sqlite-base" if native else name)
    checksum = manifest["sha256"][program]
    db_key = "input/" + ("15.t10.def" if native else engine + ".db")
    source_hash = manifest["sha256"][db_key]
    folder = root / str(number) / name
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder / "verified.json"
    if not receipt.exists():
        space(root, 36)
        memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                          if line.startswith("MemAvailable:")))
        require(memory >= 32 * 2**20, "less than 32 GiB available memory")
        require(digest(root / program) == checksum, "executable changed")
        attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=folder))
        output = attempt / "export.def"
        if not native:
            verify_db(root, engine, source_hash)
        result = measure(attempt, name, root / program, "native" if native else "read",
                         root / "input/15.t10.def", output, None if native else root / db_key)
        timing, rss = result[0] if native else result
        check_def(output, root / "input/native.def")
        if not native:
            verify_db(root, engine, source_hash)
        stats = (attempt / (name + ".time")).read_text()
        item = dict(round=number, engine=engine, stage=stage, attempt=attempt.name,
                    max_rss_kib=rss, cpu_pct=int(re.search(r"CPU this job got: (\d+)%", stats)[1]),
                    fs_inputs=int(re.search(r"File system inputs: (\d+)", stats)[1]),
                    binary_sha256=checksum, input_sha256=source_hash, def_sha256=NATIVE_HASH,
                    **{key + "_ns": timing.get(key, "NA") for key in COLUMNS})
        atomic(receipt, json.dumps(item, indent=2) + "\n")
        output.unlink()
    item = json.loads(receipt.read_text())
    require((item["round"], item["engine"], item["stage"]) == (number, engine, stage)
            and item["input_sha256"] == source_hash and item["binary_sha256"] == checksum
            and item["def_sha256"] == NATIVE_HASH and item["total_ns"] > 0 and item["max_rss_kib"] > 0,
            f"bad receipt: {receipt}")
    return item


def report(records, rounds):
    index = {(item["round"], item["engine"], item["stage"]): item for item in records}
    expected = {key for key in schedule() if key[0] <= rounds}
    require(1 <= rounds <= ROUNDS and set(index) == expected and len(records) == len(expected),
            "incomplete or duplicate measurements")

    def series(engine, stage, field="total_ns"):
        scale = 2**20 if field == "max_rss_kib" else 1e9
        return [index[number, engine, stage][field] / scale for number in range(1, rounds + 1)]

    def paired(left, right, operation):
        return median(operation(first, second) for first, second in zip(left, right))

    def effects(engine, previous, stage):
        before, after = series(engine, previous), series(engine, stage)
        nets = [series(engine, name, "Net_ns") for name in (previous, stage)]
        saved = paired(before, after, lambda old, new: old - new)
        net = paired(*nets, lambda old, new: old - new)
        gain = paired(before, after, lambda old, new: 100 * (1 - new / old))
        wins = sum(old > new for old, new in zip(before, after))
        return saved, net, gain, wins

    native = series("native", "def")
    lines = [f"**cherry13 · test10 · {rounds} 轮，{len(records)} 次整库读取。** "
             "基线和各候选都在本批重测。原生 DEF 计 def_init，数据库计完整 edadb_read。", "",
             "| 实现 | 完整读（s） | 读 / DEF | 普通 Net（s） | 进程峰值 RSS（GiB） |",
             "|---|---:|---:|---:|---:|",
             f"| 原生 DEF | {median(native):.2f} | 1.00× | — | {median(series('native','def','max_rss_kib')):.2f} |"]
    for engine, title in TITLES.items():
        for stage in ("base", "p8", "p12"):
            times = series(engine, stage)
            ratio = paired(times, native, lambda elapsed, text: elapsed / text)
            lines.append(f"| {title} {label(stage)} | {median(times):.2f} | {ratio:.2f}× | "
                         f"{median(series(engine, stage, 'Net_ns')):.2f} | "
                         f"{median(series(engine, stage, 'max_rss_kib')):.2f} |")
    lines.extend(["", "耗时取中位数；读 / DEF 为同轮耗时比的中位数，越小越好。P12 是当前保留版。"
                  "Net 已包含在完整读中；RSS 覆盖整个进程，包括校验导出。", ""])
    for engine, title in TITLES.items():
        totals = []
        for previous in ("base", "p8"):
            saved, net, gain, wins = effects(engine, previous, "p12")
            speed = paired(series(engine, previous), series(engine, "p12"), lambda old, new: old / new)
            totals.append(f"相对{label(previous)}节省 {saved:+.2f} s（{gain:+.2f}%，{speed:.3f}×，"
                          f"{wins}/{rounds} 轮更快），其中 Net 节省 {net:+.2f} s")
        gap = paired(series(engine, "p12"), native, lambda current, text: current - text)
        totals.append(f"相对原生 DEF {'多用' if gap >= 0 else '少用'} {abs(gap):.2f} s")
        lines.append(f"- **{title} P12**：" + "；".join(totals) + "。")
    lines.extend(["", "### 各阶段独立效果", "",
                  "对照列指定分母。节省 = 对照 − 候选，降幅 = 1 − 候选 / 对照，正数更快。"
                  "差值、比例均逐轮计算后取中位数，不相加。实验项不进入下一步，也不据此自动更改生产代码。"])
    for engine, stages in STEPS.items():
        lines.extend(["", f"#### {TITLES[engine]}", "",
                      "| 阶段与改动 | 对照 | 旧 → 新（s） | 节省（s） | 降幅 | Net 节省（s） | 更快 |",
                      "|---|---|---:|---:|---:|---:|---:|"])
        retained = []
        parent = "base"
        for stage in stages[1:]:
            previous = EXPERIMENTS.get(stage, parent)
            saved, net, gain, wins = effects(engine, previous, stage)
            suffix = "（实验）" if stage in EXPERIMENTS else ""
            lines.append(f"| {label(stage)} {DETAIL[stage]}{suffix} | {label(previous)} | "
                         f"{median(series(engine, previous)):.2f} → {median(series(engine, stage)):.2f} | "
                         f"{saved:+.2f} | {gain:+.2f}% | {net:+.2f} | {wins}/{rounds} |")
            if not suffix:
                retained.append((saved, stage, wins))
                parent = stage
        saved, stage, wins = max(retained)
        if saved > 0:
            lines.extend(["", f"保留步骤中，配对节省时间最多的是 **{label(stage)} {DETAIL[stage]}**"
                          f"（{saved:.2f} s，{wins}/{rounds} 轮更快）。"])
    slow = sum(item["cpu_pct"] < 90 for item in records)
    lines.extend(["", f"校验：{len(records)}/{len(records)} 次导出与原生 DEF 逐字节一致，数据库读取前后摘要一致。"
                  f"进程 CPU 使用率低于 90% 的记录有 {slow} 条，全部保留。"])
    return "\n".join(lines) + "\n"


def publish(root, manifest):
    source = Path(manifest["source"])
    core = source / "../../core"
    for directory, key in ((source, "checkout"), (core, "core")):
        require(git(directory, "branch", "--show-current") == manifest["branch"]
                and git(directory, "rev-parse", "HEAD") == manifest[key], "branch or commit changed")
    destination = source / "results/cherry13-serial" / root.name
    report_path = source / DOC
    original = (root / DOC).read_text()
    require(digest(root / DOC) == manifest["doc_sha256"] and original.count(MARKER) == 1, "template changed")
    result = (root / "summary.md").read_text().strip()
    links = " · ".join(f"[{name}](results/cherry13-serial/{root.name}/{name})" for name in FILES[:2])
    updated = original.replace(MARKER, result + "\n\n" + links)
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=".publishing-", dir=destination.parent))
        for name in FILES:
            shutil.copy2(root / name, folder / name)
        folder.rename(destination)
    require(all(digest(destination / name) == digest(root / name) for name in FILES), "archive conflict")
    if report_path.read_text() != updated:
        require(digest(report_path) == manifest["doc_sha256"], "report edited; see independent summary.md")
        atomic(report_path, updated)


def run_all(root, manifest):
    configure(root, manifest)
    records = []
    jobs = list(schedule())
    for position, (number, engine, stage) in enumerate(jobs, 1):
        status = f"RUNNING {position}/{len(jobs)} round={number} {engine}-{stage}"
        atomic(root / "status", status + "\n")
        item = execute(root, manifest, number, engine, stage)
        records.append(item)
        print(time.strftime("%F %T"), "VERIFIED", position, engine, stage, item["total_ns"] / 1e9, flush=True)
        with (root / "samples.tsv.tmp").open("w") as stream:
            writer = csv.DictWriter(stream, list(item), delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
        (root / "samples.tsv.tmp").replace(root / "samples.tsv")
        if position == len(jobs) or jobs[position][0] != number:
            atomic(root / "progress.md", report(records, number))
    atomic(root / "summary.md", report(records, ROUNDS))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("prepare")
    freeze.add_argument("root", type=Path)
    freeze.add_argument("binaries", type=Path)
    actions.add_parser("run")
    actions.add_parser("publish")
    args = parser.parse_args()
    require(socket.gethostname().split(".")[0] == "cherry13", "cherry13 only")
    if args.action == "prepare":
        prepare(args.root.resolve(), args.binaries.resolve())
        return
    root = HERE.parent
    require(HERE.name == "code", "run the frozen copy under RUN/code/")
    manifest = json.loads((root / "manifest.json").read_text())
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "run":
            stopped = threading.Event()
            atomic(root / "status", "CHECKING\n")
            threading.Thread(target=heartbeat, args=(root, stopped), daemon=True).start()
            try:
                run_all(root, manifest)
            except BaseException:
                atomic(root / "status", "FAILED " + (root / "status").read_text())
                raise
            finally:
                stopped.set()
            atomic(root / "status", "COMPLETE_PENDING_PUBLISH\n")
        require((root / "status").read_text().strip() in ("COMPLETE_PENDING_PUBLISH", "PUBLISHED"),
                "no completed run to publish")
        publish(root, manifest)
        atomic(root / "status", "PUBLISHED\n")
        print(time.strftime("%F %T"), "PUBLISHED", root / "summary.md", flush=True)


if __name__ == "__main__":
    main()
