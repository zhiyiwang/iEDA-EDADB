# Sky130 GCD filler：Ordered Scan 读、DuckDB Appender 写

**结论：** 同批对照中，DuckDB 用 Ordered Scan 替代 Lookup，完整读取快 **77.08×**；Appender v2 相比 v1，完整写入快 **8.07×**。两项是不同实验，均非相对文本的加速比。当前版本仍慢于 SQLite 和原生 DEF。

## 改了什么

| 里程碑 | 实现 | 同批 DuckDB 完整命令耗时 |
|---|---|---:|
| Ordered Scan v1 | 按父键有序扫描子表，不再为每个父对象重发查询 | 读 20,741.590 → 269.106 ms |
| Appender v1 | 保留 41 张关系表和 PK/FK，把逐行 INSERT 改为按表批写 | 写 25,050.681 → 7,313.538 ms |
| Appender v2 | 每次转换一个 Shadow，多个根对象共用批次；先刷父表，再刷子表，最后提交事务 | 写 7,197.441 → 891.646 ms |

v2 写入的仍是 **34,358 行**，非空刷批从 **6,962 次降到 111 次**，不是少写了数据。代码顺序：[iEDA Net writer](../../../manager/builder/def_builder/def_write_edadb.cpp#L709) → [insertGenerated](../../core/include/edadb.h#L389) → [DuckDB 写算子](../../core/include/edadb/backend/duckdb/DbTableOpInsert4Duckdb.h#L139) → [DbAppendBatch](../../core/include/edadb/backend/duckdb/DbAppendBatch.h#L60)。

## Sky130 filler 读写结果：历史基线与 Appender v1、v2

版本：`milestone/ieda-edadb-duckdb-relational-appender-v2`（iEDA `d398f2cb9` / core `95e5083`）。输入：Sky130 GCD 放置后的 `iPL_filler_result.def`，**726,155 字节、2,604 个实例、677 个普通 Net**。

| 对比实验 | 输入 DEF 大小（字节） | 输入文件或定位清单 | 原始测量数据 |
|---|---:|---|---|
| Sky130 filler（原始设计） | 726,155 | [iPL_filler_result.def](../../../../../scripts/design/sky130_gcd/result/iPL_filler_result.def) | [Appender v1/v2 配对](../../test/core_relational/results/family-batch/filler.tsv)；[SQLite/DuckDB 四路复测](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/samples.tsv) |
| 100 MB routed（复制扩展的单设计） | 100,396,389 | [规模实验清单](../../test/core_relational/results/family-batch/scale/manifest.json)，不是 filler 放大 | [阶段耗时](../../test/core_relational/results/family-batch/scale/diagnostic-100mb.tsv)；[DuckDB 刷批与提交探针](../../test/core_relational/results/family-batch/scale/duckdb-probe-100mb.tsv) |

大小为未压缩输入 DEF 的实际字节数，不含 LEF，也不是生成的数据库大小。

前九行为 Ordered Scan 历史批次（CPU 2），“当前版”指当时的逐行 INSERT 版本。最后两行是 Appender v1、v2 的同批对照（CPU 12）。读／文本、写／文本均以**各自同批**的原生 DEF 为分母：历史批次为 **75.307 / 8.536 ms**，Appender 批次为 **74.256 / 8.457 ms**。

| 实现（读取方式） | 读取 ms | 读／文本 | 写入 ms | 写／文本 |
|---|---:|---:|---:|---:|
| 原始 iEDA（DEF 文本） | 75.307 | 1.00× | 8.536 | 1.00× |
| SQLite 未优化（Lookup） | 18,947.358 | 251.60× | 1,895.904 | 222.11× |
| SQLite 已优化（Lookup） | 138.163 | 1.83× | 376.497 | 44.11× |
| SQLite 已优化（Ordered） | **125.956** | **1.67×** | 376.497¹ | 44.11× |
| DuckDB 初版，默认 40 线程（Lookup） | 23,491.114 | 311.94× | 29,217.822 | 3,422.89× |
| DuckDB 初版，1 线程（Lookup） | 20,765.823 | 275.75× | 24,830.308 | 2,908.89× |
| DuckDB 当前版，1 线程（Lookup） | 20,741.590 | 275.43× | 24,872.923 | 2,913.89× |
| DuckDB 当前版，1 线程（Ordered） | **269.106** | **3.57×** | 24,872.923¹ | 2,913.89× |
| DuckDB 当前版，1 线程，补 13 个父键索引（Lookup） | 20,841.220 | 276.75× | — | — |
| DuckDB Appender v1，1 线程（Ordered） | 268.517 | 3.62× | 7,197.441 | 851.06× |
| DuckDB Appender v2，1 线程（Ordered） | 270.885 | 3.65× | **891.646** | **105.43×** |

¹ 历史批次同一库分别用 Lookup 和 Ordered 读，写入时间是同一组样本；补 13 个索引只测读，不填写入。

两批均在 cherry13 预热 1 轮、正式 5 轮取中位数。数据库写含建表和提交；文本不额外加 fsync。LEF 加载和校验不计时。[历史样本](../../../../../scripts/edadb/performance/duckdb-filler/results/full-comparison/samples.tsv) · [v1/v2 配对样本](../../test/core_relational/results/family-batch/filler.tsv) · [独立四路复测（不重复列表）](../../../../../scripts/edadb/performance/duckdb-filler/results/appender-v2-fourway/samples.tsv) · [发布验收](../../test/core_relational/results/family-batch/v2-verification.json)

## 如何演示

**汇报要点（复核已有样本，没有重跑）：**

- v1 每个 Net 调用结束就刷尾批；v2 让多个 Net 共用批次。显式事务下各表合计 2,048 行或整组结束时刷新，PK/FK、事务和写入的 34,358 行不变。非空刷批 6,962 → 111 次。
- filler 五轮中位数：完整写入 7,197.441 → 891.646 ms，v2 相对 v1 快 8.07×；完整读取 268.517 → 270.885 ms，没有加速。
- 独立四路复测：SQLite Ordered 读/写 129.405 / 398.547 ms，DuckDB v2 为 255.623 / 928.524 ms，耗时比分别为 1.98×、2.33×。另一组 100 MB routed 诊断中，5.33 s 读差额有 4.11 s 在普通 Net 恢复；写差额主要在普通 Net 写入（16.72 s）和最终 design COMMIT（11.11 s）。这些阶段差额不外推为 filler 的耗时占比。

在 cherry13 仓库根目录运行。此命令比较 **Appender v1 与 v2**；不是重跑上表的 SQLite 双读法。现场测 1 轮，正式测量将 `--rounds` 改为 `5`。

```bash
out=$(mktemp -d /tmp/sky130-appender.XXXXXXXX)
python3 src/database/edadb/test/core_relational/compare_family.py \
  --native /tmp/ieda-compare.LaZAQ4aa/bin-native/iEDA \
  --sqlite /tmp/edadb-appender-v2.ueX3pwfM/sqlite/iEDA \
  --before /tmp/ieda-core-relational.c96GGbgb/final-fp64/iEDA \
  --after /tmp/edadb-appender-v2.ueX3pwfM/duckdb/iEDA \
  --input scripts/design/sky130_gcd/result/iPL_filler_result.def \
  --cpu 12 --warmups 1 --rounds 1 --out "$out/results"
cat "$out/results/samples.tsv"
```

[Appender 新旧写入样本](../../test/core_relational/results/family-batch/filler.tsv) · [10／100 MB 规模对照](../../test/core_relational/results/family-batch/scale/results.md) · [Ordered Scan v1 总结](sky130-filler-ordered-scan-summary.md)
