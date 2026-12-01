# DuckDB 写入：只改 Instance，整库能快多少？

**Sky130 GCD filler：完整保存从 4,597 ms 降至 1,793 ms，六轮配对均更快；仍慢于 SQLite 的 391 ms 和原生 DEF 的 8.56 ms。** 两个 DuckDB 对照均沿用上轮的普通 Net 嵌套方案。此次不改 Net、读路径、表结构、主外键或持久性，只改变 Instance 的写入接口。

## 完整命令：同一批次

| 从真实 iDB 写入／恢复到真实 iDB | 写 ms | 读 ms |
| --- | ---: | ---: |
| 原生 iEDA DEF 文本 | 8.558 | 75.755 |
| iEDA + SQLite：关系表、Ordered 读 | 391.073 | 128.664 |
| iEDA + DuckDB：普通 Net 嵌套，Instance 逐行 INSERT | 4,597.376 | 173.177 |
| iEDA + DuckDB：同一程序，Instance 改用 Appender | **1,793.342** | **173.194** |

- **写**：按轮计算“逐行 / 批写”，中位 **2.556×**（2.542–2.597×）；节省 **2,803.794 ms**，约 **60.9%**。批写后仍是同轮 SQLite 耗时的 **4.55 倍**、原生 DEF 的 **209.72 倍**。
- **读**：复用现有 reader。逐轮旧/新耗时比 **0.994–1.002**，没有稳定的读取收益。文件的物理表示不要求相同；衡量的是重开后恢复出的内容。
- **口径**：cherry13，Release，CPU 2，DuckDB 1.5.6 单线程，SQLite 3.37.2；输入 726,155 B，2,604 个 Instance。每条路线独立预热一次，正式六轮交替串行；LEF 在计时外，写完整新库，另起进程读回。整库测量关闭分段计时和调用探针；阶段诊断另跑，不与整库时间相加。iEDA 基点 `071d1e7fd`、core `03b43ee`，未替换冻结二进制。[原始计时](../../test/nested_net/instance_append/results/commands.tsv) · [版本指纹及回滚记录](../../test/nested_net/instance_append/results/manifest.json)

## 改动为什么有效

[已归档的 Instance writer](../../test/nested_net/instance_append/def_write_edadb.cpp#L419) 在显式开启 `IEDA_DUCKDB_INSTANCE_APPENDER=1` 时才换路径。[写入实现](../../test/nested_net/instance_append/duckdb_instance_append.h#L51)复用同一条设计事务连接、原 `toShadow` 和 `TABLE4CLASS` 的字段顺序；一行仍代表一个 Instance。按声明类型把标量追加到同一个 Appender，空内联对象展开为相同数量的 NULL 列。循环结束显式关闭 Appender，再继续写后续 family；这不是一次新提交。未新增另一份 DDL 或手写 19 列清单。

| 写入阶段（独立三轮中位，ms） | 逐行 INSERT | 仅 Instance 批写 |
| --- | ---: | ---: |
| Instance（含转换及写完该表） | **2,769.593** | **8.673** |
| SpecialNet（仍逐行） | 1,118.213 | 1,096.690 |
| Pin / 普通 Net | 171.497 / 30.460 | 166.264 / 30.388 |
| init / create | 69.678 / 50.558 | 64.777 / 50.846 |
| design 数据提交 | 316.656 | 328.988 |

**收益来自消除两千多次执行，而非减少两千多次提交。** 两组始终共用原来的 design 事务；数据提交没有变快。写进程峰值 RSS（含输入 iDB/LEF）三次中位为 295,388 / 293,600 KiB，未见为加速而大幅增加整库内存；不代表每个数据集都如此。[阶段样本](../../test/nested_net/instance_append/results/stages.tsv)

**验证写对了什么**

- 独立计数：Instance 的预编译 INSERT Execute / 引擎重新绑定由 **2,604 / 2,604** 降到 **0 / 0**。这是预编译调用次数，不是写入行数；重开后两边仍有 **2,604 行、19 列**，双向 `EXCEPT ALL` 差异 **0 行**。
- 每轮导出与同批原生 DEF 相同。filler 本身的 Halo/RouteHalo 均为空；另为一个 Instance 增加非空值，验证坐标扩展量、soft 标志、距离及上下层名字。两条写路径均用未改 reader 恢复，与该变体的原生导出一致。早先尝试的综合 fixture 使原生旧程序在导出阶段退出 139，不拿它作成功证据。
- 重复名字触发真实 PK 冲突：两种写法均返回失败，独立进程重开后 41 张表总行数为 0；另外在普通 Net 刷出后注入失败也未留下部分 design。这是事务回滚证明，不是断电测试。[探针与审计](../../test/nested_net/instance_append/results/audit.json) · [源码、内存与产物指纹](../../test/nested_net/instance_append/results/source.json) · [复现命令](../../test/nested_net/instance_append/README.md)

## 首次持久保存：批写还有哪些成本省不掉？

取上述原生 DEF 已编码好的 **726,155 字节**，不再遍历任何 iDB 对象。cherry13 同一 ext4 卷，每次新建文件，四条路径串行轮换，预热 1 次、正式 8 轮，关闭后独立进程校验内容。下表取**无构建负载**的复测，不混入首次与链接重叠的批次。

| 同一份字节保存到新文件 | 中位 ms | 计时边界 |
| --- | ---: | --- |
| 普通文件 | 0.634 | 独占创建、完整 write、close，不显式同步 |
| 普通文件，显式持久化 | 38.626 | 同上，含文件 fsync 和父目录 fsync |
| SQLite，单 BLOB | 82.408 | 开库、单事务建表和插入、提交、关闭 |
| DuckDB，单 BLOB | 196.028 | 同上，原同步配置；不用 ORM |

**同一个原生写命令的独立诊断**：在实际 `def_save` 返回后，立即对同一个输出文件和父目录执行 fsync。端到端从保存开始至收到同步成功应答的中位数是 **49.527 ms**（包含进程间应答）；其中 `def_save` 中位 **9.032 ms**，POSIX 同步段中位 **37.940 ms**。总计直接计时，不将独立中位数相加。产品比较分母仍是上表原口径的 **8.558 ms**。这些是指定硬件和实现的观测，不是数据库的理论下界；单 BLOB 也不具备关系表的查询和局部更新能力。[控制实验、原始样本与复现](../../test/nested_net/save_floor/README.md)

**下一步**：先试 SpecialNet 的批写，只换接口，不先换布局。它在候选里仍占约 **1.10 秒**，有七张关系表；直接照搬 Instance 的单表 Appender 不安全，必须验证父表先刷出、子 FK 可见、整批失败能回滚。再在相同约束、提交和完整读回条件下决定是否值得嵌套。暂不优化普通 Net 的约 30 ms，也不通过关闭同步来宣布超过文本。
