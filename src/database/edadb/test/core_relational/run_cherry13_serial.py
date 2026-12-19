"""Freeze the cherry13 inputs and run the paired relational benchmark serially."""
import argparse
import csv
import fcntl
import io
import json
import os
from pathlib import Path
import shutil
import socket
from statistics import median
import subprocess
import tempfile
import threading
import time

from run_relational_p0 import COLUMNS, INPUTS, NATIVE_HASH, SB_HASH, SB_INPUTS, check_def, digest, measure, require

HERE = Path(__file__).resolve().parent
DRIVERS = (Path(__file__).name, "physical_roundtrip.tcl", "run_relational_p0.py", "run_test10_layers.py",
           "summarize_sb12_layers.py", "summarize_superblue12.py")
DATASETS = {"sb12": ("floorplan.def", SB_HASH, SB_INPUTS), "test10": ("15.t10.def", NATIVE_HASH, INPUTS)}
ENGINES = {"native": "iEDA DEF 文本", "sqlite": "SQLite Ordered", "baseline": "DuckDB 优化前（GetValue）",
           "p0": "DuckDB P0（列向量直读）", "p3": "DuckDB P0–P3（含父键和下标优化）"}
WRITERS = ("sqlite", "baseline", "p0", "p3")
READERS = WRITERS[1:]
FIELDS = ["dataset", "round", "attempt", "engine", "mode", "file_origin", "output_bytes", "max_rss_kib",
          *[field + "_ns" for field in COLUMNS], "file_sha256", "def_sha256"]
FILES = ("manifest.json", "samples.tsv", "summary.md")


def atomic(path, content):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def table(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def git(directory, *args):
    return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()


def space(path, gib):
    require(shutil.disk_usage(path).free >= gib * 2**30, f"need at least {gib} GiB free at {path}")


def prepare(args):
    root = args.output.resolve()
    require(not root.exists(), "choose a new run directory; resume an existing one using its frozen runner")
    require(git(HERE, "branch", "--show-current") == "perf/relational-v3", "not on perf/relational-v3")
    root.parent.mkdir(parents=True, exist_ok=True)
    space(root.parent, 35 + 37 * args.rounds)
    expected = {}
    for line in (HERE / "results/relational-p0/inputs.sha256").read_text().splitlines():
        checksum, name = line.split()
        expected[name] = checksum
    with (HERE / "results/relational-read/versions.tsv").open() as stream:
        versions = {row["stage"]: row for row in csv.DictReader(stream, delimiter="\t")}
    expected["p3/iEDA"] = versions["p3"]["iEDA_sha256"]
    require(expected["p0/iEDA"] == versions["p0"]["iEDA_sha256"], "inconsistent P0 identity")
    inputs = {name: args.bundle / name for name in expected}
    inputs["p3/iEDA"] = args.final
    for name in DRIVERS:
        inputs["code/" + name] = HERE / name
    root.mkdir(mode=0o700)
    for name, source in inputs.items():
        target = root / name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source, target)
        actual = digest(target)
        require(name not in expected or actual == expected[name], f"wrong input or binary: {source}")
        expected[name] = actual
    manifest = dict(host="cherry13", rounds=args.rounds, cpu=2, threads=1, branch="perf/relational-v3",
                    source=str(HERE), checkout=git(HERE, "rev-parse", "HEAD"),
                    core=git(HERE / "../../core", "rev-parse", "HEAD"), sha256=expected,
                    created=time.strftime("%F %T %z"), kernel=os.uname().release)
    configure(root, manifest)
    atomic(root / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    atomic(root / "status", "READY\n")
    print(f"READY {root} ({args.rounds} rounds per dataset; not started)")


def configure(root, manifest):
    require(os.access("/usr/bin/time", os.X_OK) and shutil.which("cmp") and shutil.which("grep"),
            "missing /usr/bin/time, cmp or grep")
    for key in list(os.environ):
        if key.startswith(("EDADB_", "IEDA_", "NET_WRITE_")) or key == "LD_PRELOAD":
            del os.environ[key]
    os.environ.update(LD_LIBRARY_PATH=str(root / "lib"), LC_ALL="C", IEDA_EDADB_READ_MODE="ordered",
                      EDADB_BENCH_DUCKDB_THREADS="1", EDADB_STAGE_TIMING="1")
    os.sched_setaffinity(0, {manifest["cpu"]})
    for name in WRITERS:
        binary = root / name / "iEDA"
        require(os.access(binary, os.X_OK), f"not executable: {binary}")
        libs = subprocess.check_output(["ldd", binary], text=True)
        library = "libsqlite3.so.0" if name == "sqlite" else "libduckdb.so"
        require("not found" not in libs and str(root / "lib" / library) in libs, f"library mismatch: {binary}")
    for dataset, (_, _, inputs) in DATASETS.items():
        for filename, checksum in inputs.items():
            require(manifest["sha256"][f"{dataset}/{filename}"] == checksum, f"unexpected {filename}")


def rotate(items, offset):
    split = offset % len(items)
    return items[split:] + items[:split]


def one_round(root, dataset, number, directory):
    filename, reference, _ = DATASETS[dataset]
    source = root / dataset / filename
    os.environ.update(SOURCE=str(source.parent), EDADB_BENCH_COMBINED_LEF=str(int(dataset == "test10")))
    native = directory / "native.def"
    rows = []

    def execute(label, engine, mode, output, database=None, input_def=source):
        message = f"{dataset}/{number} {directory.name} {label}"
        print(time.strftime("%F %T"), message, flush=True)
        atomic(root / "status", "RUNNING " + message + "\n")
        return measure(directory, label, root / engine / "iEDA", mode, input_def, output, database)

    def record(engine, mode, origin, result, path, checksum):
        timing, rss = result
        require(timing["total"] > 0 and rss > 0 and path.stat().st_size > 0, "invalid measurement")
        rows.append(dict(zip(FIELDS, [dataset, number, directory.name, engine, mode, origin,
                          path.stat().st_size, rss, *[timing.get(key, "NA") for key in COLUMNS],
                          checksum, reference])))

    native_times = execute("native", "sqlite", "native", native)
    require(digest(native) == reference, "unexpected native DEF")
    reopened = directory / "reopened.def"
    execute("reopen", "sqlite", "native", reopened, input_def=native)
    check_def(reopened, native)
    for mode, timing in zip(("read", "write"), native_times):
        record("native", mode, "native", timing, native, reference)

    for writer in rotate(WRITERS, number - 1):
        database = directory / (writer + ".db")
        require(not database.exists(), "not a fresh database")
        result = execute(writer + "-write", writer, "write", directory / "unused.def", database)
        require(not Path(str(database) + ".wal").exists(), f"uncheckpointed database: {database}")
        checksum = digest(database)
        record(writer, "write", writer, result, database, checksum)
        readers = rotate(READERS, (number - 1) // 2) if writer == "baseline" else (writer,)
        for reader in readers if number % 2 else reversed(readers):
            label = reader + "-read-" + writer
            output = directory / (label + ".def")
            result = execute(label, reader, "read", output, database)
            check_def(output, native)
            require(digest(database) == checksum, f"database changed: {database}")
            record(reader, "read", writer, result, database, checksum)
    return rows


def checked(rows, dataset, number):
    expected = {(engine, mode, engine) for engine in ENGINES for mode in ("read", "write")}
    expected.update((engine, "read", "baseline") for engine in ("p0", "p3"))
    keys = {(row["engine"], row["mode"], row["file_origin"]) for row in rows}
    require(keys == expected and len(rows) == len(expected), "incomplete or duplicate rows")
    hashes = {row["engine"]: row["file_sha256"] for row in rows if row["mode"] == "write"}
    for row in rows:
        require(row["dataset"] == dataset and int(row["round"]) == number and int(row["total_ns"]) > 0
                and row["def_sha256"] == DATASETS[dataset][1] and row["file_sha256"] == hashes[row["file_origin"]],
                f"invalid receipt: {dataset}/{number}")
    return rows


def report(rows, rounds):
    lines = ["# cherry13 · DEF、SQLite 与 DuckDB 关系表", "",
             f"每套设计 {rounds} 轮，CPU 2，DuckDB 1 线程。数据库均使用 Ordered；写入均为新库，DuckDB 使用 Appender v2。",
             "完整命令计时，不含预加载 LEF 和读后导出；写入含新库初始化、建表与提交，DEF 不另加 fsync。",
             "时间取中位数；耗时比逐轮除以同一设计的 DEF 时间后取中位数，越小越好。每轮重开导出均与原生 DEF 一致。",
             "原始阶段耗时、峰值 RSS、文件摘要见 [samples.tsv](samples.tsv)，程序和输入见 [manifest.json](manifest.json)。"]
    for dataset, title in (("sb12", "Superblue12 · 布局 DEF 155.14 MB"), ("test10", "ISPD19 test10 · 布线 DEF 1.81 GB")):
        index = {(int(row["round"]), row["engine"], row["mode"], row["file_origin"]): row
                 for row in rows if row["dataset"] == dataset}

        def seconds(engine, mode, origin=None):
            return [int(index[num, engine, mode, origin or engine]["total_ns"]) / 1e9 for num in range(1, rounds + 1)]

        def ratio(numerators, denominators):
            return median(num / den for num, den in zip(numerators, denominators))

        lines += ["", "## " + title, "", "各版读取自己写出的文件。", "",
                  "| 实现 | 读 s | 读 / DEF | 写 s | 写 / DEF | 文件大小 |", "|---|---:|---:|---:|---:|"]
        for engine, label in ENGINES.items():
            read, write = seconds(engine, "read"), seconds(engine, "write")
            size = median(int(index[num, engine, "write", engine]["output_bytes"]) for num in range(1, rounds + 1))
            display = f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.2f} MB"
            lines.append(f"| {label} | {median(read):.2f} | {ratio(read, seconds('native', 'read')):.2f}× "
                         f"| {median(write):.2f} | {ratio(write, seconds('native', 'write')):.2f}× | {display} |")
        lines += ["", "三版 DuckDB 在同轮读同一份优化前的库；加速比 = 旧 / 新，越大越快。", "",
                  "| 同库对照 | 旧读 s | 新读 s | 加速比 | 新版更快 |", "|---|---:|---:|---:|---:|"]
        for old, new in (("baseline", "p0"), ("p0", "p3"), ("baseline", "p3")):
            before, after = [seconds(name, "read", "baseline") for name in (old, new)]
            wins = sum(left > right for left, right in zip(before, after))
            lines.append(f"| {ENGINES[old]} → {ENGINES[new]} | {median(before):.2f} | {median(after):.2f} "
                         f"| {ratio(before, after):.3f}× | {wins}/{rounds} |")
    return "\n".join(lines) + "\n"


def publish(root, manifest):
    source = Path(manifest["source"])
    require(git(source, "branch", "--show-current") == manifest["branch"]
            and git(source, "rev-parse", "HEAD") == manifest["checkout"],
            "checkout changed; keep results in run directory and publish on original branch")
    destination = source / "results/cherry13-serial" / root.name
    if destination.exists():
        require(all(digest(root / file) == digest(destination / file) for file in FILES),
                f"refusing to overwrite different results: {destination}")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".publishing-", dir=destination.parent))
        for file in FILES:
            shutil.copy2(root / file, temporary / file)
        temporary.rename(destination)
    print("PUBLISHED", destination / "summary.md", flush=True)


def run_all(root, manifest):
    configure(root, manifest)
    for name, checksum in manifest["sha256"].items():
        require(digest(root / name) == checksum, f"frozen file changed: {name}")
    rounds = manifest["rounds"]
    rows = []
    for dataset in DATASETS:
        for number in range(1, rounds + 1):
            folder = root / dataset / str(number)
            folder.mkdir(exist_ok=True)
            receipt = folder / "verified.tsv"
            if receipt.exists():
                with receipt.open() as stream:
                    batch = checked(list(csv.DictReader(stream, delimiter="\t")), dataset, number)
                print("RESUME verified", dataset, number, flush=True)
            else:
                space(root, 32 + (6 if dataset == "sb12" else 31))
                memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                                  if line.startswith("MemAvailable:")))
                require(memory >= 32 * 2**20, "less than 32 GiB available memory")
                directory = Path(tempfile.mkdtemp(prefix="attempt-", dir=folder))
                batch = checked(one_round(root, dataset, number, directory), dataset, number)
                atomic(receipt, table(batch))
                print(time.strftime("%F %T"), "VERIFIED", dataset, number, flush=True)
            rows.extend(batch)
    atomic(root / "samples.tsv", table(rows))
    atomic(root / "summary.md", report(rows, rounds))
    print("COMPLETE", root / "summary.md", flush=True)


def heartbeat(root, stopped):
    while not stopped.wait(60):
        print(time.strftime("%F %T"), (root / "status").read_text().strip(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("prepare", help="copy verified inputs and executables, without running iEDA")
    freeze.add_argument("output", type=Path)
    freeze.add_argument("--bundle", type=Path, default=Path("/tmp/relational-p0.RScK2nhR/bundle"))
    freeze.add_argument("--final", type=Path, default=Path("/tmp/edadb-read-stages.IL74yLRo/final/iEDA"))
    freeze.add_argument("--rounds", type=int, choices=range(1, 6), default=5)
    actions.add_parser("run", help="run or resume from the prepared copy")
    actions.add_parser("publish", help="retry archiving a completed run from the prepared copy")
    args = parser.parse_args()
    require(socket.gethostname().split(".")[0] == "cherry13", "run on cherry13 only")
    if args.action == "prepare":
        prepare(args)
        return
    root = HERE.parent
    require(HERE.name == "code" and (root / "manifest.json").is_file(), "use the prepared copy in RUN/code/")
    manifest = json.loads((root / "manifest.json").read_text())
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "run":
            atomic(root / "status", "CHECKING\n")
            stopped = threading.Event()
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
                "no complete report to publish")
        publish(root, manifest)
        atomic(root / "status", "PUBLISHED\n")


if __name__ == "__main__":
    main()
