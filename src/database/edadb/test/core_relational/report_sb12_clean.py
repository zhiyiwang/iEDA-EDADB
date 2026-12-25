"""Render and publish one fully validated batch, without incorporating historical timings."""
import csv
from hashlib import sha256
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile

from paired_dataset import INSTANCE_SQL, ROWS, TEST10

ENGINES = ("sqlite", "duckdb")
NAMES = {"native": "原生 iEDA DEF", "sqlite": "SQLite Ordered", "duckdb": "DuckDB Ordered + Appender v2"}
REPORT = "ispd19-test10-layers.md" if TEST10 else "superblue12-layers.md"
DATA = Path("results/ispd19-test10-layers/clean-paired" if TEST10 else "results/sb12-layers/paired")


def samples(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def render(folder, before, revisions, rounds):
    originals = samples(folder / "original.tsv")
    stages = samples(folder / "stages.tsv")
    commands = samples(folder / "commands.tsv")
    families = samples(folder / "families.tsv")
    database = samples(folder / "db.tsv")
    verified = samples(folder / "db-verify.tsv")

    def series(rows, field, **filters):
        values = []
        for number in rounds:
            item, = [row for row in rows if row["round"] == str(number)
                     and all(row[key] == value for key, value in filters.items())]
            values.append(int(item[field]) / 1e9 if field.endswith("_ns") else float(item[field]))
        return values

    def original(engine, mode):
        return series(originals, mode + "_ns", route=engine)

    def command(engine, case, field="total"):
        return series(commands, field + "_ns", backend=engine, case=case)

    def delta(after, prior):
        return [new - old for new, old in zip(after, prior, strict=True)]

    def ratio(after, prior):
        return median(new / old for new, old in zip(after, prior, strict=True))

    def measurement(values, prior=None):
        elapsed = f"{median(values):.3f}"
        return elapsed if prior is None else f"{elapsed}（{median(delta(values, prior)):+.3f}）"

    design = "ISPD 2019 test10" if TEST10 else "Superblue12"
    lines = [f"# {design}：PK/FK 读写与读取消融", ""]
    add = lines.append

    def heading(number, title):
        anchor = "sec-" + number.replace(".", "-")
        add(f'\n<a id="{anchor}" name="{anchor}"></a>\n\n{"#" * (2 + number.count("."))} {number} {title}\n')

    def table(columns):
        add("| " + " | ".join(columns) + " |")
        add("|:---|" + "---:|" * (len(columns) - 1))

    def row(*values):
        add("| " + " | ".join(map(str, values)) + " |")

    def contrast(rows, column, key, labels, **filters):
        prior = {}
        for name, label in labels:
            cells = []
            for engine in ENGINES:
                values = series(rows, column, backend=engine, **{key: name}, **filters)
                cells.append(measurement(values, prior.get(engine)))
                prior[engine] = values
            row(label, *cells)

    if not TEST10:
        todo = before.split('## TODO:', 1)[1].split('<a id="sec-1"', 1)[0].strip()
    add(f"**本次实测**：cherry13，iEDA `{revisions['iEDA'][:10]}`，EDADB `{revisions['EDADB'][:10]}`。"
        "两套 Release 全新构建；同机固定 CPU 2、DuckDB 1 线程，串行五轮，不主动清缓存。"
        "每轮重新写库，原版、独立 SQL 和消融版读同一份库。")
    add("\n**读表**：单位秒，五轮中位数。耗时比和差值均逐轮配对后取中位数，不删异常轮。"
        "只对同一进程的非重叠阶段核对总和；分项中位数不一定加回总中位数。")
    heading("1", "数据集与原生 iEDA 对照")
    if TEST10:
        description = before.split("## 1 数据集与原生 iEDA 对照", 1)[1].split('<a id="sec-1-2"', 1)[0]
        add(description.strip().replace("首轮 SQLite 库", "历史 SQLite 库"))
        add("\n按 [Tcl](physical_roundtrip.tcl) 仅加载一次合并的 tech.lef，再加载布线后 DEF 或同轮新库。LEF 加载不计入读写。")
        heading("1.2", "完整设计与原生 DEF 对照")
    else:
        add("[Superblue12](datasets.md)：布局阶段，输入 DEF 155.14 MB，1,287,037 个实例、1,293,413 条普通网、"
            "4,767,082 条实例引脚引用，无普通网布线。先加载 tech.lef、cells.lef，均不计入下表。\n")
    unit, scale = ("GB", 1e9) if TEST10 else ("MB", 1e6)
    table(["完整命令", "读", "读／文本", "写", "写／文本", f"输出 {unit}（最小–最大）"])
    for route in ("native", *ENGINES):
        cells = []
        for mode in ("read", "write"):
            values = original(route, mode)
            cells.extend([measurement(values), f"{ratio(values, original('native', mode)):.2f}×"])
        sizes = series(originals, "bytes", route=route)
        row(NAMES[route], *cells, f"{min(sizes)/scale:.2f}–{max(sizes)/scale:.2f}")
    add("\n[完整命令](results/sb12-layers/paired/original.tsv)：文本只取 native 的 def_init / def_save，不额外 fsync；"
        "reopened 用于校验。数据库计整个 edadb_read / edadb_write，含命令内的开库、建表及事务提交，"
        "不含进程退出和读后导出。两者持久性要求不同。")
    if TEST10:
        add("\n进程峰值 RSS 取自 /usr/bin/time -v，覆盖整个进程，非单个命令的内存增量。\n")
        table(["进程峰值 RSS（GiB）", "读", "写"])
        for route in ("native", *ENGINES):
            sizes = [median(series(originals, mode + "_rss_kib", route=route)) / 2**20 for mode in ("read", "write")]
            if route == "native":
                row(NAMES[route], f"{sizes[0]:.2f}", "与读同进程")
            else:
                row(NAMES[route], *(f"{size:.2f}" for size in sizes))
    heading("2", "读取")
    heading("2.1", "原版命令各阶段")
    table(["M1 / M2", "SQLite", "DuckDB"])
    for field, label in [("init", "初始化"), ("roots", "读取并恢复 15 类对象"), ("Instance", "其中：Instance"),
                         ("Net", "其中：普通 Net"), ("inside_other", "adapter 内其余"), ("outside", "adapter 外其余"),
                         ("total", "完整读取")]:
        row(label, *(measurement(series(stages, field + "_ns", backend=engine, mode="read")) for engine in ENGINES))
    add("\nadapter 外其余 = Tcl 命令 − C++ Session，包含后处理，不是数据库执行时间。"
        "[原始分段](results/sb12-layers/paired/stages.tsv) · [计时方法](timing-methods.md#m2)\n")
    table(["完整诊断 R5 内直接计时", "SQLite", "DuckDB"])
    for family in ("Instance", "Net"):
        for field, label in (("load_ns", "读取并保存"), ("sort_ns", "排序"), ("restore_ns", "恢复")):
            row(f"{family} {label}", *(measurement(series(families, field, backend=engine,
                family=family, case="r5")) for engine in ENGINES))
    add("\n这六项来自 R5，不从原版扣减。")
    heading("2.2", "单独重放 SQL：取完行与取完值")
    table(["同后端 D4 − D1", "SQLite", "DuckDB"])
    row("逐格读取与转换的净增量", *(f"{median(delta(series(database, 'read_s', backend=engine, variant='scalar'), series(database, 'read_s', backend=engine, variant='cursor'))):+.3f}" for engine in ENGINES))
    add(f"\n两者都执行同一后端的 {len(ROWS)} 条查询，不生成 iDB。见 [D 组每一步](#sec-2-5-1)。")
    heading("2.3", "DuckDB：全列重放与三列替换")
    add("独立程序取所有列，iEDA 只换引脚引用的三列。只用后者判断完整读的收益，见 [§2.6.2](#sec-2-6-2)。")
    heading("2.4", "诊断程序与原版")
    add("无探针重链接版和 R5 各自与同轮原版对比，见 [§2.7](#sec-2-7)。"
        "本批不混入历史 M6 采样、M7 逐调用计时或 M8 系统调用追踪结果。")
    heading("2.5", "消融：每次改变什么")
    add("括号是相对上一行的配对增量，负号表示更快。D 独立串行重放；R 在 iEDA 中交织推进游标；"
        "N 只改变 Net R2 内的一段。三者不相加，R − D 不能当作 ORM 独占开销。")
    heading("2.5.1", f"D：{len(ROWS)} 条 SELECT，不生成 Shadow")
    table(["独立程序停止点", "SQLite", "DuckDB"])
    contrast(database, "read_s", "variant", [
        ("prepare", "D0 prepare：只准备语句"), ("cursor", "D1 cursor：取完结果并数行"),
        ("nulls", "D2 nulls：逐格判空"), ("borrowed", "D3 borrowed：取值，借用文本"),
        ("scalar", "D4 scalar：取值，文本复制为 std::string")])
    scalar = series(database, "read_s", backend="duckdb", variant="scalar")
    vector = series(database, "read_s", backend="duckdb", variant="vector")
    row("另测 vector：逐列取值，相对 D4", "—", measurement(vector, scalar))
    add("\n[性能版](results/sb12-layers/paired/db.tsv)不计算字段摘要，开库在计时外。"
        "D1 起逐条核对行数；D3、D4、vector 另跑[带摘要校验版](results/sb12-layers/paired/db-verify.tsv)。"
        "[逐条 SQL](results/sb12-layers/paired/sql.tsv) · [方法](timing-methods.md#m9-db)\n")
    table(["另跑的 D4", "SQLite", "DuckDB"])
    row("含摘要（相对无摘要 D4）", *(measurement(series(verified, "read_s", backend=engine, variant="scalar"),
         series(database, "read_s", backend=engine, variant="scalar")) for engine in ENGINES))
    if TEST10:
        statements = samples(folder / "sql.tsv")
        add("\n36 条 SELECT 合计返回 93,571,096 行。它是查询返回量，不是全库表行数；部分根表为恢复交付顺序另查一次。")
        add("\n以下为同轮 D4 中普通网子查询的计时，已含在 D4 内，不含父子匹配或生成 C++ 对象。\n")
        table(["查询 / 行数", "SQLite D4", "DuckDB D4"])
        for index, label in [(31, "实例引脚引用"), (32, "Wire"), (33, "Segment"), (34, "ViaRef"), (36, "Point")]:
            row(f"{label} / {ROWS[index - 1]:,}", *(measurement(series(statements, "elapsed_ns",
                backend=engine, variant="scalar", query=str(index))) for engine in ENGINES))
    heading("2.5.2", "R：从遍历到 iDB 对象")
    if TEST10:
        add("Net R0 对 Wire 和 Segment 仍读取分组所需的键，继续匹配所有下级行，不构造叶子列表。"
            "R1 起按原映射读取布线字段。每次 Net 诊断均[核对五类子记录数](results/sb12-layers/paired/commands.tsv)。\n")
    add("[单类计时窗口](results/sb12-layers/paired/families.tsv)，不是整库时间。"
        "R0 已遍历该类的全部记录；R1 已填充 Shadow。R2 改变保留和释放时机，差值并非一次插入的成本。\n")
    for family, prefix in (("Instance", "inst"), ("Net", "net")):
        table([family, "SQLite", "DuckDB"])
        contrast(families, "window_ns", "case", [
            (prefix+"0", "R0 遍历计数，Net 还匹配父子键"), (prefix+"1", "R1 解码为 Shadow，逐个释放"),
            (prefix+"2", "R2 保留所有 Shadow"), (prefix+"3", "R3 按原顺序排序"),
            ("r4", "R4 恢复 iDB 对象并释放 Shadow")], family=family)
        add("")
    heading("2.5.3", "整库 R4 与 R5：后处理")
    table(["同一后端分别运行", "SQLite", "DuckDB"])
    contrast(commands, "total_ns", "case", [("r4", "整库 R4，不做后处理"), ("r5", "整库 R5，执行后处理")])
    row("其中：R5 直接计时的三项之和", *(measurement([sum(parts) for parts in zip(*[
        command(engine, "r5", field) for field in ("buildNet", "buildBus", "log")], strict=True)]) for engine in ENGINES))
    add("\n[整库 R5 − R4](timing-methods.md#m9-post)包括进程间波动。三项直接计时已经包含在 R5 中。")
    heading("2.6", "普通 Net 的实例引脚引用")
    if TEST10:
        add("三个版本都完整恢复布线，仅改变 3,954,278 条实例引脚引用的处理，不能用 N 估算 Point 或 Segment 的成本。")
    heading("2.6.1", "N：只改变 Net R2 中的引脚引用处理")
    table(["Net 读取阶段，不含排序和恢复", "SQLite", "DuckDB"])
    contrast(families, "load_ns", "case", [("pin0", "N0 匹配并计数"), ("pin1", "N1 读成临时引用，随即释放"),
             ("net2", "N2 解码并保留在列表，即 Net R2")], family="Net")
    heading("2.6.2", "DuckDB 只改三列的完整读取")
    base = command("duckdb", "r5")
    changed = command("duckdb", "vector")
    diff = delta(changed, base)
    add(f"实例名、引脚名和顺序号改为[直接读列向量](timing-methods.md#m9-vector)，其余路径不改。"
        f"R5 **{measurement(base)} s**，vector **{measurement(changed)} s**，"
        f"配对差 **{median(diff):+.3f} s**（{(ratio(changed,base)-1)*100:+.2f}%），{sum(value<0 for value in diff)}/5 轮更快。"
        "这不是 D 组全列取值实验。")
    heading("2.7", "原版与诊断版：逐轮核对完整读取")
    add("三版都计完整的 edadb_read。baseline 按消融版的构建步骤重编和重链接，但不加停止点。"
        "R5 另有计数、SQL 记录和分段读钟。两次进程的耗时本来就不要求相等。\n")
    table(["后端 / 轮次", "原版", "baseline", "R5", "baseline − 原版", "R5 − baseline", "R5 − 原版"])
    for engine in ENGINES:
        raw = original(engine, "read")
        relink = command(engine, "baseline")
        full = command(engine, "r5")
        series_list = [raw, relink, full, delta(relink, raw), delta(full, relink), delta(full, raw)]
        for number, values in zip(rounds, zip(*series_list, strict=True), strict=True):
            row(f"{engine} / {number}", *(f"{value:.3f}" for value in values))
        row(f"**{engine} 中位数**", *(f"**{median(values):.3f}**" for values in series_list))
    add("\n[完整读样本](results/sb12-layers/paired/commands.tsv) · [每步差值、范围和变慢轮数](results/sb12-layers/paired/summary.tsv)")
    heading("2.8", "读耗时差异")
    for engine in ENGINES:
        gap = delta(command(engine, "r5"), original(engine, "read"))
        add(f"- {NAMES[engine]}：R5 − 原版中位数 **{median(gap):+.3f} s**，范围 "
            f"{min(gap):+.3f} 至 {max(gap):+.3f} s。")
    for field, label in (("Net", "普通 Net"), ("Instance", "Instance"), ("outside", "adapter 外其余")):
        parts = [series(stages, field + "_ns", backend=engine, mode="read") for engine in ENGINES]
        add(f"- 原版 {label}：DuckDB − SQLite 中位数 **{median(delta(parts[1],parts[0])):+.3f} s**。")
    heading("3", "写入")
    heading("3.1", "原版新库写入：各阶段与对象")
    table(["M1 / M2", "SQLite", "DuckDB"])
    for field, label in [("init", "初始化"), ("schema", "建表事务（含提交）"), ("begin", "数据事务 BEGIN"),
                         ("roots", "写入 15 类对象"), ("Instance", "其中：Instance"), ("Net", "其中：普通 Net"),
                         ("commit", "数据事务 COMMIT"), ("inside_other", "adapter 内其余"),
                         ("outside", "adapter 外其余"), ("total", "完整写入")]:
        row(label, *(measurement(series(stages, field + "_ns", backend=engine, mode="write")) for engine in ENGINES))
    add("\n子项不重复相加。没有在正式命令上加逐接口探针或 strace，不把提交等同于磁盘等待。")
    heading("4", "复现与核验")
    add("[环境和指纹](results/sb12-layers/paired/experiment.txt) · [数据库前后指纹](results/sb12-layers/paired/databases.tsv) · "
        "[双后端编译](build_sb12_clean.sh) · [运行与校验](run_sb12_clean.sh) · [方法](timing-methods.md#m9)")
    add("\n每轮导出 DEF 对照原生写回；两份库在当轮读取前后逐个核对哈希。"
        f"R/N 不计算字段摘要。诊断版逐条比对 SELECT，Instance 提前停止时比前 {INSTANCE_SQL} 条，其余比 {len(ROWS)} 条；"
        "原版与无探针版不打印 SQL。保留完整计时和差值，不用独立实验拼出总时间。")
    add("\n从仓库根复算：\n\n```bash\nbench=src/database/edadb/test/core_relational\n"
        "data=$bench/results/sb12-layers/paired\npython3 -B \"$bench/summarize_sb12_stops.py\" \"$data\" | diff -u \"$data/summary.tsv\" -\n```")
    if TEST10:
        add("\n重跑使用单独的新目录，输出 DEF 校验后删除，数据库在每轮读前、读后对照指纹后删除。"
            "全部通过才更新本页。已有结果目录不会被覆盖。")
        add("\n[数据提取和重跑命令](test10-reproduce.md) · [本轮查询](results/sb12-layers/paired/sql/1-duckdb.sql)")
        text = "\n".join(lines).replace("results/sb12-layers/paired", DATA.as_posix())
        return text.replace(
            'python3 -B "$bench/summarize_sb12_stops.py"', 'M9_DESIGN=test10 python3 -B "$bench/summarize_sb12_stops.py"').rstrip() + "\n"
    add("\n## TODO: " + todo)
    return "\n".join(lines).rstrip() + "\n"


def publish(work, target):
    source = work / "src-sqlite/src/database/edadb/test/core_relational"
    revisions = dict(line.split() for line in (work / "revisions.txt").read_text().splitlines())
    before = (work / "before.md").read_text()
    raw = work / "out"
    archive = work / "verified"
    archive.mkdir()
    for filename in ("original", "stages", "databases", "db", "db-verify", "sql", "summary"):
        shutil.copy(raw / (filename + ".tsv"), archive)
    for filename in ("commands", "families"):
        shutil.copy(raw / "run" / (filename + ".tsv"), archive)
    shutil.copy(work / "experiment.txt", archive)
    shutil.copytree(raw / "sql", archive / "sql")
    for filename in ("original", "stages", "databases", "db-verify"):
        if not samples(archive / (filename + ".tsv")):
            raise ValueError("Missing paired measurements: " + filename)
    if any(item["field_mode"] != "perf" for item in samples(archive / "db.tsv")):
        raise ValueError("expected independent performance runs")
    summary = subprocess.check_output([sys.executable, "-B", source / "summarize_sb12_stops.py", archive])
    if summary != (archive / "summary.tsv").read_bytes():
        raise ValueError("archived summary does not reproduce")
    with (archive / "inputs.sha256").open("w") as manifest:
        for entry in sorted(archive.rglob("*")):
            if entry.is_file() and entry.name != "inputs.sha256":
                print(sha256(entry.read_bytes()).hexdigest(), " " + str(entry.relative_to(archive)), file=manifest)
    report = render(archive, before, revisions, range(1, 6))
    (work / REPORT).write_text(report)
    active = subprocess.check_output(["git", "-C", target, "rev-parse", "HEAD"], text=True).strip()
    if active != revisions["iEDA"] or (target / REPORT).read_text() != before or (target / DATA).exists():
        raise RuntimeError(f"Checkout, report or destination changed. Review {work / REPORT} and {archive}")
    with tempfile.TemporaryDirectory(dir=target) as scratch:
        temporary = Path(scratch)
        shutil.copytree(archive, temporary / "data")
        (temporary / REPORT).write_text(report)
        (temporary / "data").rename(target / DATA)
        (temporary / REPORT).replace(target / REPORT)
    print("Published", target / REPORT)


if __name__ == "__main__":
    publish(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
