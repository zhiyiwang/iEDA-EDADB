单位秒，仅报通过原生导出校验的路线。10 MB 复用历史分阶段诊断的 3 轮中位数；其余档为单次完整设计样本。

|机器|GB|路线|读命令|写命令|读初始化|读对象或 DEF 读|写初始化|建表|建表提交|写对象或 DEF 写|数据或整库提交|进程峰值 GiB|
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|cherry13|0.01|原生 DEF|1.131|0.139|—|1.131|—|—|—|0.139|—|0.35|
|cherry13|0.01|DuckDB 嵌套/自动|1.052|1.131|0.043|0.927|0.073|0.011|—|0.576|0.455|0.44|
|cherry13|0.01|DuckDB 嵌套/排除 FSST|1.050|1.110|0.043|0.924|0.087|0.011|—|0.581|0.437|0.44|
|cherry13|0.01|SQLite PK/FK|1.958|3.122|0.000|1.873|0.000|0.006|0.116|2.459|0.509|0.35|
|cherry13|0.1|原生 DEF|13.469|2.265|—|13.469|—|—|—|2.265|—|1.65|
|cherry13|0.1|DuckDB 嵌套/自动|11.777|7.820|0.043|10.901|0.073|0.011|—|5.335|2.352|1.96|
|cherry13|0.1|DuckDB 嵌套/排除 FSST|11.809|7.746|0.043|10.930|0.073|0.011|—|5.328|2.285|1.96|
|cherry13|0.1|SQLite PK/FK|21.684|28.538|0.001|20.856|0.000|0.006|0.083|24.771|3.679|1.66|
|cherry13|1|原生 DEF|349.084|27.010|—|349.084|—|—|—|27.010|—|14.42|
|cherry13|1|DuckDB 嵌套/自动|321.796|77.671|0.044|310.728|0.091|0.011|—|63.977|13.499|16.07|
|cherry13|1|DuckDB 嵌套/排除 FSST|314.165|72.394|0.044|305.772|0.071|0.011|—|60.202|11.988|16.11|
|cherry13|1|SQLite PK/FK|405.714|253.478|0.001|397.602|0.000|0.006|0.089|250.793|2.590|14.55|
|pomelo|0.01|原生 DEF|0.374|0.057|—|0.374|—|—|—|0.057|—|0.35|
|pomelo|0.01|DuckDB 嵌套/自动|0.457|0.344|0.029|0.379|0.023|0.005|—|0.213|0.099|0.44|
|pomelo|0.01|DuckDB 嵌套/排除 FSST|0.457|0.332|0.029|0.382|0.023|0.005|—|0.212|0.085|0.44|
|pomelo|0.01|SQLite PK/FK|0.729|0.934|0.000|0.682|0.000|0.003|0.001|0.914|0.016|0.35|
|pomelo|0.1|原生 DEF|4.563|0.548|—|4.563|—|—|—|0.548|—|1.65|
|pomelo|0.1|DuckDB 嵌套/自动|4.789|2.767|0.033|4.280|0.076|0.008|—|1.906|0.751|2.03|
|pomelo|0.1|DuckDB 嵌套/排除 FSST|4.811|2.631|0.027|4.308|0.023|0.005|—|1.890|0.689|2.06|
|pomelo|0.1|SQLite PK/FK|7.826|9.355|0.000|7.351|0.004|0.005|0.001|9.200|0.144|1.66|
|pomelo|1|原生 DEF|94.851|5.384|—|94.851|—|—|—|5.384|—|14.40|
|pomelo|1|DuckDB 嵌套/自动|105.874|25.712|0.026|101.005|0.027|0.005|—|21.840|3.788|16.08|
|pomelo|1|DuckDB 嵌套/排除 FSST|105.942|25.081|0.026|101.132|0.022|0.005|—|21.430|3.537|16.12|
|pomelo|1|SQLite PK/FK|139.050|95.113|0.000|134.236|0.002|0.003|0.001|94.625|0.481|14.55|

未计入上表：
- cherry13 / 10 GB / 原生 DEF：failed RuntimeError('resource guard: available=58848456704, reserved=17179869184, process_swap=90112')
- cherry13 / 10 GB / DuckDB 嵌套/自动：not_run 10gb native reference unavailable after actual trial
- cherry13 / 10 GB / DuckDB 嵌套/排除 FSST：not_run 10gb native reference unavailable after actual trial
- cherry13 / 10 GB / SQLite PK/FK：not_run 10gb native reference unavailable after actual trial
- cherry13 / 20 GB / 原生 DEF：failed RuntimeError('resource guard: available=64617541632, reserved=17179869184, process_swap=2195456')
- cherry13 / 20 GB / DuckDB 嵌套/自动：not_run 20gb native reference unavailable after actual trial
- cherry13 / 20 GB / DuckDB 嵌套/排除 FSST：not_run 20gb native reference unavailable after actual trial
- cherry13 / 20 GB / SQLite PK/FK：not_run 20gb native reference unavailable after actual trial
- pomelo / 10 GB / 原生 DEF：failed RuntimeError('resource guard: available=67289174016, reserved=17916389785, process_swap=12337152')
- pomelo / 10 GB / DuckDB 嵌套/自动：not_run 10gb native reference unavailable after actual trial
- pomelo / 10 GB / DuckDB 嵌套/排除 FSST：not_run 10gb native reference unavailable after actual trial
- pomelo / 10 GB / SQLite PK/FK：not_run 10gb native reference unavailable after actual trial
- pomelo / 20 GB / 原生 DEF：failed RuntimeError('resource guard: available=55070453760, reserved=18855932313, process_swap=80465920')
- pomelo / 20 GB / DuckDB 嵌套/自动：not_run 20gb native reference unavailable after actual trial
- pomelo / 20 GB / DuckDB 嵌套/排除 FSST：not_run 20gb native reference unavailable after actual trial
- pomelo / 20 GB / SQLite PK/FK：not_run 20gb native reference unavailable after actual trial
