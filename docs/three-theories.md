# 三理论分析

在「个股分析」选择 A 股或指数，打开「三理论分析」并切换日线、周线和月线。回放日期会截断输入。页面、CLI 和助手共用后端结果，页面计算无需配置模型。使用分时盘中行情时看现有个股详情。本模块只用已收盘原始日 K。

## 输入和复核

- 价格使用不复权原始 OHLC。除权除息可能产生价格跳变，结果会反映原始价格结构。回放使用本地现存历史数据，历史源文件被修订后的旧版本需要由外部快照保留。
- 最多读取 420 根目标周期 K 线。周月 K 取周期内首开、末收、最高和最低，按可用交易日历确认当前周期结束。缺少可验证的日历覆盖时保守排除当前周或月。
- 波浪标签有发生日和确认日。缠论的线段证据时间保留上游字段，笔级买卖点保留为候选。波浪候选按已观察结构和跨尺度结果排序，分数是规则排序分。
- 江恩选定同一周期的一根 K 线为锚。手动尺度采用每根 K 线的价格变动量。自动尺度取截至锚点最近摆动斜率中位数。九方图采用平方根向两侧旋转，回绕到非正平方根的下方价位为空。时价窗分别按自然日、交易所开市日和实际第 N 根 K 线显示。有日期的交易所窗口使用观察时点已经公布的日历，超出覆盖范围的格为空。

## 计算实现与取舍

| 模块 | 参考与实现 | 已覆盖范围 |
| --- | --- | --- |
| 缠论 | 比较 Vespa314/chan.py 与 lushi78778/chan-lun 的同样本结构后，选择锁定 MIT 发布包 `chan-lun-core==1.2.6`。该包直接返回结构、端点证据和机器可读结果。 | 包含、分型、第 81／106 课成笔、线段、笔／段级中枢、趋势和盘整背驰、一二三类笔级买卖候选。 |
| 波浪 | 参考 Vibe-Trading 的滞后确认思路、SmarterSystems 的目标和失效结构、NexusHero 的主备计数设计，按 888 的数据契约独立实现。 | 双向推动、倾斜三角、锯齿、普通／扩张／顺势平台、收敛／扩张三角、复合调整的 ABC 组合子集、形成中推动及 C 浪候选、多尺度排序、内部细分证据、斐波那契目标与失效边界。 |
| 江恩 | 参考 WaveCycle-BigA 的锚点与分档、Open-Alpha-Lab 的显式时间单位，独立实现角度和日历计算。 | 九档扇形、九方图、八分位、1×1 时价方正参考价、多周期投影及价格与时间共振。 |

参考项目包括 [chan-lun-core](https://github.com/lushi78778/chan-lun/tree/adf9cad)、[chan.py](https://github.com/Vespa314/chan.py/tree/7d123ab)、[Vibe-Trading](https://github.com/HKUDS/Vibe-Trading/tree/7ee39fc)、[SmarterSystems](https://github.com/SmarterSystems/ElliottWavesEngine/tree/ddfc230)、[NexusHero](https://github.com/NexusHero/ElliotWaveAnalyzer/tree/21173af)、[WaveCycle-BigA](https://github.com/YShiLMu/WaveCycle-BigA/tree/b08d57d) 和 [Open-Alpha-Lab](https://github.com/Guillain-RDCDE/Open-Alpha-Lab/tree/08970c36/studies/447-gann-angles)。

## CLI 与助手

```bash
tsp --session stock theories 002358.SZ --query period=week --query as_of=2026-11-27
tsp --session stock theories 002358.SZ --query period=day --query bi_standard=106
tsp --session stock theories 002358.SZ --query anchor=2026-11-25 --query anchor_side=high --query price_per_bar=0.25
```

向面板助手提出「对比 002358.SZ 日线和周线的波浪、缠论结构与江恩窗口」时，助手分别查询并解读有界输出。页面和 CLI 可读取完整分析结果。

## 验收口径

已检测无未来 K 线读取、未完成周期、两向浪型和反例、角度量纲、九方图与三种时间轴、API 参数及助手一致性。高级缠论的严格区间套需要连续、已确认的次级走势和历史可用时间。当前数据出口尚未提供该证据链，页面对应展示笔级候选。波浪对调节浪依赖可观察的拐点和内部路径，尚需扩充复杂混合调整、领先／终结倾斜、跨周期递归与真实标注集。江恩的星历派、历史时价校准以及 A 股样本外结果属于未验收范围。
