"""Publish verified samples from scale_family.py; safe to invoke again on the same run."""
import argparse
import csv
import json
from pathlib import Path


def publish(run, destination):
    evidence = Path(__file__).resolve().parent / "results/family-batch"
    prior = json.loads((evidence / "10mb.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    selection = json.loads((run / "resume.json").read_text()) if (run / "resume.json").exists() else manifest
    assert all(prior[key] == manifest[key] for key in ("cpu", "host", "driver_sha256", "binaries"))
    data = {}
    with (evidence / "10mb.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["round"] == "0":
                data["10mb", row["route"]] = row
    with (run / "samples.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["size"] not in selection["inputs"]:
                continue
            assert int(row["bytes"]) == manifest["inputs"][row["size"]]["bytes"]
            data[row["size"], row["route"]] = row
    for (size, _), row in data.items():
        assert data[size, "native"]["def_sha256"] == row["def_sha256"]
    destination.mkdir(exist_ok=True, parents=True)
    def put(name, content):
        tmp = destination / (name + ".tmp")
        tmp.write_text(content)
        tmp.replace(destination / name)
    put("manifest.json", (run / "manifest.json").read_text())
    if (run / "resume.json").exists():
        put("resume.json", (run / "resume.json").read_text())
    put("verified.tsv", "size\troute\tread_us\twrite_us\tdef_sha256\n" + "".join(
        f"{size}\t{route}\t{row['read_us']}\t{row['write_us']}\t{row['def_sha256']}\n" for (size, route), row in data.items()))
    sizes = {"10mb": prior["bytes"], **{k: v["bytes"] for k, v in selection["inputs"].items()}}
    labels = {"10mb": "10 MB", "100mb": "100 MB", "1gb": "1 GB"}
    lines = ["# DuckDB 关系表 Appender：单设计规模对照", "",
             "同一 Sky130 GCD routed DEF 的逻辑对象与布线复制、重命名生成单设计。10 MB 复制 16 份，100 MB 复制 152 份。大小为输入 DEF 的十进制字节数，不是数据库大小。",
             "cherry13，CPU 12，DuckDB 单线程；单轮，读写单位秒。10 MB 复用上一批实测，其余入表规模在本批运行。数据库使用 PK/FK 和 Ordered 读，非嵌套版。每个数据库均另起进程重开导出，须与同批原生 DEF 的 SHA-256 相同才入表。",
             "计时从 Tcl 命令开始至返回；写包含开库、建表、数据插入和提交，不含写前解析及命令后关闭；读包含开库和 iDB 恢复，不含校验导出。输入预读、LEF 加载、散列均在计时外。", "",
             "| 单设计 | 输入字节 | 原生 DEF 读 / 写 | SQLite 读 / 写 | DuckDB 原 Appender 读 / 写 | DuckDB 多个对象共用批次 读 / 写 | DuckDB 写加速（原 / 新） | 新版耗时 / 文本耗时（读 / 写） |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for size, nbytes in sizes.items():
        cells = []
        for route in ("native", "sqlite", "before", "after"):
            sample = data.get((size, route))
            cells.append(" / ".join(f"{int(sample[key])/1e6:.3f}" for key in ("read_us", "write_us")) if sample
                         else ("失败，见运行日志" if (run / f"{size}-{route}/error.txt").exists() else "未取得校验样本"))
        speed = (f"{int(data[size,'before']['write_us'])/int(data[size,'after']['write_us']):.2f}×"
                 if (size, "before") in data and (size, "after") in data else "—")
        relative = (" / ".join(f"{int(data[size,'after'][key])/int(data[size,'native'][key]):.2f}×"
                               for key in ("read_us", "write_us")) if (size, "after") in data else "—")
        lines.append("| " + " | ".join([labels[size], f"{nbytes:,}", *cells, speed, relative]) + " |")
    lines += ["", f"已验证 **{len(data)}/{4*len(sizes)}** 个规模与实现组合。空项不做外推；单轮时间不代表多轮中位数。",
              "原始微秒与 DEF 指纹：[verified.tsv](verified.tsv)；输入、二进制与调度：[manifest.json](manifest.json)。",
              "10 MB 的独立批次：[原始记录](../10mb.tsv)；[四路配置](../10mb.json)。", ""]
    if "1gb" in manifest["inputs"] and "1gb" not in sizes:
        lines += ["1 GB 已按要求停止，未产生经往返校验的样本，不计入分母、不估算耗时。[调整后的运行范围](resume.json)。", ""]
    put("results.md", "\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    publish(args.run, args.destination)
