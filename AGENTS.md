# iEDA-EDADB 工作约定

本仓库集成 iEDA、DEF adapter 和 EDADB。这里规定任务边界和验收标准，不指定模型。
按任务查阅 [EDADB 工作索引](agent.md)；[Codex 与 GPT-6.3 Astra 配置](md/codex_vscode_understand_anything_setup.md)只用于环境问题。

## 任务边界

- 以用户要求的交付物为准。“先讨论”就提供证据、方案和取舍，不改实现；已要求实施时，在范围内完成修改、验证和必要的修正。某条路径受阻可换等价方法；换数据集、改变持久性或降低验收标准须先确认。
- 用当前源码、原始样本和可复现的反例核对假设。区分观察、推断和未验证项。长任务在关键节点简报进展、剩余工作和阻塞；请求心跳时，按实际进度估算，不虚报完成时间。
- 涉及版本或修改时先核对 `git status -sb`、`git submodule status -- src/database/edadb/core` 及子模块工作区。父仓库固定的提交、实际 checkout 和独立 EDADB 克隆不是一回事。保留用户改动，不自动切换、重置或清理工作区。
- 提交、推送、创建或移动里程碑是独立操作，只做明确要求的步骤。涉及两个仓库时分别列出差异；交付 core 改动先固定子仓库提交，再更新父仓库指针。不要提交构建目录、大型设计、生成数据库或临时日志。

## 按改动选择验证

- **文档**：核对路径、命令、链接及引用的原始证据。文档调整不触发大规模构建或重跑性能实验；说明是复算还是新测。
- **iEDA / adapter**：从仓库根执行。默认构建入口 `bash build.sh -j <并发数>`；已配置的构建目录可用 `cmake --build <构建目录> --target iEDA -j <并发数>`。先确认构建目录、二进制和后端匹配本次源码。
- **DEF 往返**：用 `RUN_DIR="$(mktemp -d)" bash scripts/edadb/demo/demo.sh filler` 做最小验证（默认 `bin/iEDA`，可用 `IEDA_BIN` 指定）。同一输入和 LEF 下比较原生 `DEF → DEF` 与 `DEF → EDADB → DEF`，不要把原始 DEF 当成唯一参照。未要求时不运行完整物理设计流程。
- **EDADB core**：改动 `src/database/edadb/core/` 前查阅其 [AGENTS.md](src/database/edadb/core/AGENTS.md)。在匹配的构建目录运行 `ctest --test-dir <构建目录> --output-on-failure`，确认有相应用例执行。分别报告 core、adapter 和端到端验证，不能互相替代。
- **性能**：独立编译和隔离的正确性用例可按可用 CPU、内存并行；正式计时串行。保留原始样本，计时边界、配置和分母见[实验约定](agent.md#性能实验)。

交付前检查相关仓库的 `git diff --check`、暂存区和未跟踪文件。说明改了什么、用什么证明、哪些没验证；纯问答直接回答。
