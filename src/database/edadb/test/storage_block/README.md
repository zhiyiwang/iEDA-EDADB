# DuckDB 整库候选：从正确性门禁读到性能结果

1. [总报告第 10 节](../../docs/performance/sky130-filler-results.md#connection-options)：产品决策；两侧都是同一 Pin 批写基线、嵌套普通 Net、Ordered 读取。
2. [正确性记录](evidence/check/README.md)：默认块与小块反例、跨版本读回、34 表行差、对象图、回滚和正常重试。小库能写成功不能替代这个门槛。
3. [提交和关闭实际写了什么](io_report.md)：WAL 与主库的写请求、同步次数和发生位置。[提前设线程的真实产品观测](read_scout_product.md) 验证的是工作线程生命周期，而不是性能。
4. [正式测试口径和命令](pairs.md)：原 Tcl 命令与命令入口到正常进程退出两套时间；原生 DEF 另开进程核验。只以通过门禁的二进制、环境和实际文件块大小配对。

[代码和二进制指纹](evidence/builds.json) 固定了测量对象。保留 cherry13 上前序 Pin 构建及原始输入时，可在相同分支上运行 `python3 -B src/database/edadb/test/storage_block/build.py /tmp/my-start-one`；默认在 **/tmp 的源码副本** 上应用 [线程候选补丁](evidence/start-one.diff)，不编辑工作区。重建后二进制指纹必须重新记录并过门禁，不得直接复用旧程序的 PASS。诊断用的 `--variant explore-block` 和 `--variant guarded-block` 仅用于解释被排除的物理布局，不能用于保存用户数据。
