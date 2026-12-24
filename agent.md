# iEDA-EDADB 任务索引

Codex 自动加载的仓库规则在 [AGENTS.md](AGENTS.md)。本文件保留旧入口，按需查阅；不需要在每次任务前通读。
GPT-6.3 Astra 的使用和检查方法见[环境说明](md/codex_vscode_understand_anything_setup.md)。

## 要改哪一层

| 问题 | 从哪里开始 | 如何确认 |
|---|---|---|
| Tcl 如何调用 iDB | [调用链](src/database/edadb/docs/EDADB_DEF_READ_WRITE_ONBOARDING.md) → [builder](src/database/manager/builder/builder.cpp) | 区分原生 DEF 与 `edadb_read` / `edadb_write`，确认实际后端与读取模式 |
| 字段、顺序、对象引用 | [adapter 约束及逐类文档](src/database/edadb/docs/idb-adapter/README.md)、[DEF 顺序约定](src/database/edadb/docs/def-ieda-mapping-and-order.md) | 对照当前分支 native writer、parser 和 iDB setter，不按字段名猜测 |
| SQL、遍历、事务、Appender | [core 维护规则](src/database/edadb/core/AGENTS.md)、[后端指南](src/database/edadb/core/md/duckdb-relational-cpp-api-plan.md) | 先确认父仓库固定的 core SHA；默认 SQLite，DuckDB 需单独构建 |
| 点工具结果不一致 | [阶段验证](src/database/edadb/docs/stage-validation/README.md) | 先查原生对照是否稳定，再定位执行前后的首个差异。不要在 adapter 修复中夹带原生工具改动 |
| 跑分或做报告 | [Sky130 优化对照](src/database/edadb/docs/performance/duckdb-relational-appender.md)、[Superblue12 实测](src/database/edadb/test/core_relational/superblue12.md) | 分开本批、历史批次和带探针的诊断。引用测试实际使用的代码和输入，不默认等同当前 HEAD |

## Adapter 修改与验收

- 改某个对象族时，分别核对 [原生写出](src/database/manager/builder/def_builder/def_write.cpp)和[原生解析](src/database/manager/builder/def_builder/def_read.cpp)。同步检查 [schema](src/database/edadb/idb/edadb_idb_schema.h)、[初始化](src/database/edadb/idb/edadb_idb_init.cpp)、[写入](src/database/manager/builder/def_builder/def_write_edadb.cpp)、[恢复](src/database/manager/builder/def_builder/def_read_edadb.cpp)与对应测试。一个对象族只由一条路径创建，不能与原生回调重复构造。
- 保持 `idb::edadb_adapter` 边界；优先直接映射。需要 `edadb::Shadow<T>` 时沿用 [Shadow 接口与生命周期](src/database/edadb/core/md/shadow_scalar_vector_traversal_refactor_handoff.md)。不要把拥有裸指针的对象当作可安全复制的值。转换或查找失败向上传播，不交付半成品。
- 身份、父子归属和顺序分开验证。不能由 PK、rowid 或扫描顺序推导 vector 位置。先恢复依赖和引用，再按原 setter 顺序重建派生状态与反向引用。仅 parser 保留、writer 未输出的字段须用 SQL 或对象断言验证。
- 每个进程先加载相同的技术 LEF 和单元 LEF。开发时用受影响的合法 fixture，交付 adapter 改动前跑完整[回归](src/database/edadb/test/README.md)并核对相应 CTest。下例需支持日志断言的 SQLite 构建；去掉末尾用例名可跑全套。各进程独占数据库和输出目录，默认让脚本按资源选并发。

```bash
OUT_DIR="$(mktemp -d)" bash src/database/edadb/test/run_idb_roundtrip_regression.sh routed_irt
```

- 涉及游标或顺序时，对照默认 Lookup 和 `IEDA_EDADB_READ_MODE=ordered`，检查[反序子表、对象图与 SQL 次数](src/database/edadb/test/ordered_paths/README.md)。文本一致不能证明 Pin 引用指向原对象。
- 涉及事务时，检查失败回滚、重试及新进程重开。检查产物存在、非空、内容正确，不能只看退出码。示例见[失败注入与验收](src/database/edadb/docs/performance/acceptance.md)。
- 逐类说明和映射放在 [adapter 文档目录](src/database/edadb/docs/README.md)，不要在代码目录堆日志。保留生成 Via 的防重复恢复逻辑及相关 fixture。

## 性能实验

- 使用独立的后端构建和全新输出目录。绝对耗时用 Release、`EDADB_ENABLE_PROFILING=OFF`，区分 SQL trace、阶段计时与计数探针。记录配对版本、输入、硬件、线程、缓存、轮次和校验结果；不要把旧二进制当作新改动的验收证据。
- 读取与写入分开。报告完整命令与各阶段的计时边界，注明 LEF、建表、事务提交、关库和文本同步是否计入。不要把包含关系的时间相加，或把所有 COMMIT 时间解释成磁盘等待。
- 沿用目标报告的统计方法。Superblue12 的耗时比是同一设计、同一轮的系统耗时除以原生 DEF 耗时，再取中位数，越小越好。优化加速比另标旧版与新版的分子、分母。不得跨设计、跨批次计算收益。
- 数据和脚本：[性能测试方法](scripts/edadb/performance/README.md) · [新 LEF/DEF 数据集](src/database/edadb/docs/performance/new-lef-def-dataset.md)。单次验证、未完成的规模和诊断数据不能替代正式多轮结果。

## 历史交接

旧版分支清单、逐次实验和审计原文可用 `git show 4ba761281:agent.md` 或[固定版本](https://github.com/zhiyiwang/iEDA-EDADB/blob/4ba76128133867c4fbc1b41169c57bae2d3b5257/agent.md)查阅。历史记录不是当前分支、验收状态或技能调用规则。
