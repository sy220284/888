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

## 高级验证入口

### 缠论严格区间套

旧版 K 线分析保留笔级候选。对照 chan-lun-core 的 `replay_available` 与 `strict_nested_chain`，前者跟踪笔、线段、中枢何时可见，后者要求输入已经确认的走势类型。本次复用原生 `confirm_level_up`、严格背驰扫描和逐重区间套，直接消费带来源版本和确认时刻的走势证据。下级单元与上一重背驰段必须在时间、价格和边界上完整对齐。默认进行结构校验，选用 `travel` 时使用上游的单元波幅和作为显式力度定义。

个股页缠论标签支持导入证据 JSON 和下载结果。CLI 使用 `tsp --session stock chan-strict --body @evidence.json --yes`。请求体为 `symbol`、`price_basis`（raw/qfq/hfq）、`source_version`、`as_of`（带偏移）、`trend_level`、`parent`、可选 `layers` 和 `force_method`（`structure_only` 或 `travel`）。`parent` 与每重 `layers` 元素均为 `{level, units}`。单元字段为 `move_id, direction, start_dt, end_dt, start_price, end_price, low, high, confirmed_dt`。时间均须携带时区，计算前统一到 UTC。截止之后按上游规则忽略后缀证据，报告保留四类裁定、最内层转折价与证据不足原因。行情级别与走势级别由各自契约管理。

### 波浪子浪逐层校验

对照 NexusHero 的候选搜索与 Vibe-Trading 的拐点确认。首版要求细一级相邻拐点恰好满足规定数量。现在在父浪固定的首尾内搜索符合规则的序列，拒绝跳过区间内会破坏浪段价格范围的极值，并向更细级别递归。详情可查看子浪端点、确认时刻和细分结论。逐层搜索全部合格内部拐点，先构建不跨越极值的合法浪段图，再按剩余浪段数量剪枝。价格形态、直接细分及更深层证据分别记录，最细粒度不足时不得把几何形态视为完整确认。当前递归验证覆盖推动浪、锯齿、平台、收敛和扩张三角的细分组合，几何候选保留与细分验证不同的状态。

### 江恩时间窗留后对照

借鉴 Open-Alpha-Lab 的基线对照思路。固定比较 7、14、21、28、45、60 根 K 线窗口，基线从同一锚点后移 5 根。最后 40% 行情作为留后区间，仅评估此区间内已确认的锚点。只有预测窗口位于确认后并且双方的结果都已可观察时才入样。命中定义为窗口前后 2 根内存在指定规则识别的拐点，拐点自身需经过右侧 4 根 K 线确认。窗口与基线使用同一套数据和规则，重复目标日数量单独披露。结果为单标的、指定区间的描述性比较。

使用上游 [公开真实行情包](https://github.com/lushi78778/chan-lun/tree/adf9cad/validation) 做了同口径复跑，输入每段最后 420 根或全部可用日 K，未重选窗口参数。

| ETF 样本 | 成对窗口 | 江恩命中 | 后移基线命中 |
| --- | ---: | ---: | ---: |
| 159915，2018–2019 | 133 | 97 | 96 |
| 512880，2018–2019 | 82 | 56 | 53 |
| 518880，2021–2026 | 107 | 67 | 63 |
| 588000，2021–2023 | 97 | 52 | 55 |

这组样本的结果有正有负，合计多命中五个窗口。窗口之间有重叠，结果用于比较可复现的规则表现，尚需独立个股样本和统计检验。

## 验收口径

已检测无未来 K 线读取、未完成周期、两向浪型和反例、角度量纲、九方图与三种时间轴、API 参数及助手一致性。严格区间套已支持导入证据并校验，常规 K 线入口尚未自动生成最低级别已确认走势类型。波浪仍需扩充复杂混合调整及领先／终结倾斜的细分规则和真实标注集。江恩留后对照覆盖 K 线窗口及日线自然日、交易日窗口；后两者的独立真实样本外验证仍未验收。

## 原著规则补充

- **缠论第 38、39、102 课**：直接调用锁定版 chan-lun-core 的 `same_level_decompose` 和 `decompose_levels`。已完成线段通过排除未确认尾笔后重算取得。页面、接口和助手显示同级分解及逐级分解。这里的输入口径为线段构件，严格区间套仍以独立的已确认走势证据为准。
- **波浪**：按 Elliott 对失败五浪的定义增设候选，末浪自身找到合格五浪细分才升级为已识别。移植 [SmarterSystems ddfc230 的 DetectExtension](https://github.com/SmarterSystems/ElliottWavesEngine/blob/ddfc230/SmarterSystems.ElliottWaves.Analyzer/Analysis/WaveMath.cs) 的对数振幅比较与 1.618 阈值，输出注明它是延长幅度指引。借用该项目的倾斜浪位置表，只有父浪 1／A 或 5／C 可分别给出领先／终结倾斜分型，再校验内部结构。上游 MIT 授权全文见 [许可文本](../backend/app/indicators/licenses/smartersystems-mit.txt)。
- **江恩 GA-29/30**：将高点、低点和已知区间价差分别换算成周期。价差从两个锚点的后者开始计量，锚点在选定时刻冻结，近端价格越过原区间会给出日期。原规则采用每点对应一周期，扇形的自定义斜率仍独立使用。分数周期保留原始值，并单列达到该值所需的第一个整周期。自然日按原书 1929 年道指 386 点示例包含锚点当天，其它时间轴沿用图表步数。未到的图表日期保持为空。见 [大师课程 GA-29/30](https://www.ganngrids.com/__static/cad49e14ae74c1e3f140c1a941a1e0d3/w-d-gannmasterstockmarketcourse.pdf#page=150)。

最低层完整走势的自动识别、跨日周周期的一致浪树和原版江恩趋势指示器仍需单独验收。

## 原著辅助规则与验收口径

- 缠论第11、12、15、77、103课：复用 chan-lun-core 1.2.6 的均线体位、吻分类、均线面积与平均力度、缺口回补与强弱、MACD 双线负区规则。5/10均线为本工作台固定参数，面积和平均力度背驰均标记候选。缺口使用当前已收盘前缀，除权或缺失行情仍会影响结果，成交量证据未接入。
- 波浪：去掉内部12点压缩，按合法边与剩余步数搜索；直接细分通过不等于所有后代结构通过。跨周期浪级、完整复合调整及真实标注验证仍列为未完成。

- 江恩时间窗：日线新增自然日和交易日双轴配对留后对照，沿用固定六档周期、后移五个同轴单位、±2根K线的命中定义。只采用锚点确认日已经公布的日历，非交易日顺延至当时已知的交易日，缺失行情不顺延。周月线仍使用K线轴；自然日和交易日真实个股样本尚未验收，不能将合成回归样本当作预测有效性证据。

- 江恩趋势指示器：按《大师商品市场课程》[GrM-12，第51页](https://fliphtml5.com/kfcsw/mfrc/The_W.D._Gann_Master_Commodities_Course/54/) 的1日/3日高低点摆动核心建立日线状态机，记录极值日、反转确认日、前顶前底突破及日内歧义。这里采用相邻日高低极值、连续反向交易日和严格价格突破的明确工程口径。宽幅快速反转例外、品种报价突破缓冲、盘中高低顺序、原版其余交易规则及历史标注验证仍未验收。

- 缠论严格完成级联（第35、37课）：复用上游 strict_completion_cascade，证据包可选 completion_layers，允许独立提交覆盖走势端点及之后确认所需的细级前缀；与只覆盖上一重背驰段的 layers 区间套输入分别校验。结果显示声明层的复核状态和最晚确认时刻。上游明确要求最低级别完整走势的真实完成证据，禁止用单笔或线段直接冒充。自动识别最低级完整走势仍需分钟级行情与可复核 f1 完成规则。

- 日线外包K线同时创新高和新低时，中止受影响的未确认摆动，随后从新可辨识的方向建立走势，保留歧义日期，避免虚构确认顶底。
- 规则验收总表见 [三理论规则验收矩阵](three-theories-acceptance.md)。

## 直接移植的计算能力

- WaveCycle-BigA b08d57d：原样移入 scripts/target_calc.py 的 calculate 与倍率常量，删除 CLI 包装；波浪投射改用此函数。MIT 许可随代码保存。
- NexusHero 21173af：WaveGuidelineScorer、WaveScoringOptions、ChannelProjector 跨语言移植，硬规则先筛，软规则仅参与排序，保留比例、交替、时间、通道分项。通道先接入线性价格坐标；不是完整的上游递归语法解析器。
- Open-Alpha-Lab 08970c36 Study 447：直接移植 confirmed_pivot_lows、daily_slope、gann_regime、backtest、_sharpe、hac_t；修正锚价为最低价而非收盘价，必须传入冻结斜率，前60%校准、后40%检验，输出模型收益、基准、HAC t及成本。仅描述原始日K收盘收益模型，不模拟真实成交；原版全量样本拟合斜率不用于留后检验。
- chan-lun-core 1.2.6：直接调用 boll_bands、boll_state、boll_events、boll_bs1_hints，以及严格证据入口的 track_center_lineage、track_zhongyin、oscillation_monitor、osc_strength、zn_next_estimate。中阴分析从最近完成走势之后的确认单元开始；谱系可选 upper_level 指定升级级别。未自动生成底层确认走势。

- NexusHero 同一提交的 WaveContextDeriver、WaveContextConstraint、TopDownWaveAnalyzer 移植到 elliott_top_down：月/周/日共享同一日K前缀并各自聚合，父浪有前向目标时将方向作为硬约束，浪型类别不符乘0.6、超出价格窗口（容差15%）乘0.75，另对跨父浪起始周期的细级结构降权；保留一致/张力/矛盾裁定。无前向目标时不虚构上下文。C浪内部采用推动类预期。相邻周期的精确端点、完整递归浪树仍未建立。

## 回归修复与严格点位链

- 缺口回补要求实际价格区间完整覆盖，反向跳空越过缺口不算回补；fill_dt 在输出边界显式 ISO 序列化。手选江恩锚点的自动斜率只消费锚点时已经确认的拐点。
- 直接调用 chan-lun-core 的 classify_fx、ma_break_state、ma_strength_class。分型力度为包含处理后三K线近似；反弹均线类别从已固定下跌笔端点计算，属于笔级辅助。严格证据增加同坐标 OHLCV 与可用时间，接入 scan_first_points、analyze_point_chain、track_rounds、zhongyin_health 和 classify_bc_turn。严格转折只消费确认背驰、其确认时刻前的中枢谱系版本与其后已确认回抽；一类MACD辅助候选不提升为严格背驰证明。

## 与原著资料分支的固定对照

采用 PR #8 提交 a9b82b00ed70e5a8d6a467609bae2daee9bb8c0e 的 [江恩框架](https://github.com/sy220284/888/blob/a9b82b00ed70e5a8d6a467609bae2daee9bb8c0e/docs/research/three-theories/gann/framework.md) 第 3–12 节。新增 m402 中心螺旋（1–361）、m400/m403/m405 列式格位、六角环末、独立年/月/日周年、低起/高回/绝对高分割、m123/m125 两种同名角、触价/跳空/突破/回试事件、明确顺序的点数摆动与模拟风险预算算子。旧根式投影标现代版本；当前收盘价点数摆动是明确适配版，不能当作历史九点高低价图。日线仍不能补造日内顺序。1941 首版与未核外围环保持 source_unverified。

## 原始行情与递归证据的统一接入

原始日 K 查询统一支持股票、ETF、指数，成交量与原始 OHLC 同一分区读取；周月按已完成交易周期汇总。均线吻使用真实量，缺量单独标记。缠论 F1 按逐根可见的已完成线段前缀构造完整走势，经 F2 递归及严格背驰检查；保留行情窗口起点前提，不能从日历周期推导理论级别。波浪 ew-888-cash-v1 独立于旧版候选评分，在同一细拐点序列递归检查形态与组件语法，叶端仅为几何证据，父位未知时不选唯一主数。页面和助手展示两者的实际证据；CLI 复用完整查询接口。

- PR #8 框架 810a724：GN-T02 日内双极值保留两侧破位证据及顺序未知标记；GN-T03 独立已完成周线主趋势；GN-T08 各角线以锚点冻结斜率独立核验触位与收盘突破；GN-T15 当前反向摆动对照上次同方向完成摆动，跨顺序不明区间降级；GN-T18 用当前量与前3根真实量均值对比。以上均接入个股分析返回，页面与助手共享。中阴监视修正为从形成中枢的首单元开始，波浪树确认时刻覆盖子树最晚证据，末端截短需子浪进一步细分。

- 自动 F1 后续每一级直接调用上游中枢谱系与 MACD 条件点位链，复用同一原始 K 线时间坐标与闭合前缀，页面/助手输出层级点位。行程力度与 MACD 分别标为工程代理/辅助，不冒充原著严格力度证明。早期均线点位和即时预警复用 find_ma_points、ma_point_state；未知成交量时只保留一类辅助候选，二类量能证据缺失不放行。中阴 center_formed 事件按原生首构件索引处理（复查上游 zhongyin.py）。

- 粗周期波浪新增原始日线端点复核：周/月端点以原始日K唯一极值日还原；同价多日、缺端点或时间冲突保留待证。每个父浪腿按精确日线端点查询递归语法候选，整组通过同一父模板才输出直接子浪覆盖证据。仅对所选周/月首个语法候选计算，仍属条件数浪。
