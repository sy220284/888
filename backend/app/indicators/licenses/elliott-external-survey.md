# Elliott 外部实现调研与移植记录（2026-12-04）

为补齐 `elliott-theory-gaps` 清单的缺口，对 GitHub 上的波浪实现做了
一轮调研。结论：**没有一家可直接移植到本仓架构**（语法单一判定源、
log 口径、封闭状态枚举、confirmed_at 因果纪律）——候选要么许可证不
允许复制，要么实现深度明显低于本仓已有实现。故本轮全部缺口补齐均为
**清洁室实现**：依据 Frost & Prechter 正典与本仓纲领
`docs/research/three-theories/elliott/framework.md` 自行撰写，不复制
任何外部代码。

## 候选仓库

| 仓库 | 许可证 | 规模/活跃 | 评价 |
|---|---|---|---|
| drstevendev/ElliottWaveAnalyzer | **无 LICENSE**（保留所有权利） | Python，~209★，单波/形态模型 | 有 WavePattern/WaveCycle 等模型与 degree 字样，但无许可证即不可复制代码；其规则深度亦低于本仓 grammar。仅作「业界同样缺治理层」的旁证 |
| DrEdwardPCB/python-taew | MIT | Python ~3,000 行 | 过程式贴标启发式（Traditional/Alternative/Practical 三套），点差斐波检查，无浪级、无情景治理、无因果纪律。水平低于本仓，不移植 |
| alessioricco/ElliottWaves | MIT | Python 单文件 ~759 行 | 基础形态识别，无浪级/治理/失效生命周期。不移植 |
| SmarterSystems/ElliottWavesEngine | MIT | C# 前向投影引擎 | 本仓既有代码已按 MIT 移植其 ProjectionBuilder 与延长幅度候选（见 elliott.py/elliott_active.py 的出处注释）；C# 架构与本仓 grammar 判定源不兼容，不再扩大移植面 |
| NexusHero/ElliotWaveAnalyzer | MIT | — | 本仓既有移植来源（guidelines/channels/top_down），出处见各文件头与 nexushero-mit.txt |

`ewaves`、`ewapy` 在 GitHub 代码/仓库搜索中未找到可核实的同名波浪
数浪库（搜索结果为无关项目），故未列入候选。

## 本轮决策（按缺口）

| 缺口 | 决策 |
|---|---|
| 1 浪级体系 | 清洁室新建 `elliott_degree.py`（九级阶梯+记号+相对锚定），候选与跨周期链携带 `wave_degree`；声明相对口径，不冒充绝对浪级 |
| 2 情景治理 | 清洁室新建 `elliott_governance.py`，落实纲领 §5.3 分组三键（证据分 0–4 → 研究标记 → 组件数）与并列主数 |
| 3 延长浪结构化 | 本仓自有改造：幅度候选（源自 SmarterSystems 的既有 MIT 移植）必须再经细分推动证据确认，否则显式标 unverified；延长感知目标未做（见下） |
| 4 失效生命周期 | 本仓自有扩展：lifecycle 台账在最新 K 线击穿失效位时把消失情景带原因归档 |
| 5 斐波那契时间 | 清洁室：仅列窗口（ bar 数 + 数据内日期），不投影数据外日期 |
| 6 过冲事件序列 | **当时推迟**：需重构 classic_channel_evidence 的冻结通道事件模型，与本轮其余改动耦合风险高，价值排序靠后（后续轮已补齐，见下节） |
| 7 三角量能递减 | 清洁室小量补齐：`triangle_volume_evidence` 软证据 |
| 8 交替多维化 | **当时部分关闭**：治理层交替分项已按家族（尖锐/横向）分类判定；时间/复杂度维度未做（后续轮已补齐，见下节） |

## 后续轮：推迟项的参考-重写记录

上一轮推迟的三项与级别核算余项已在本轮补齐。方法为**参考-重写**：
先读候选仓库对该行为的处理思路（输入/输出/边界），再按本仓架构与
纲领口径原创实现；逐项出处如下。

| 项 | 行为参考 | 出处类别 | 落点 |
|---|---|---|---|
| 6 过冲事件序列 | 行为想法来自纲领 §4.2/§5.3 自述的 `touch → beyond → reentry` 序列与「同一冻结通道比较」；drstevendev/ElliottWaveAnalyzer（**无许可证**）的通道触碰记录方式仅作「业界有此行为」的旁证，未读其代码结构、未复制/转译任何代码 | 纲领清洁室（无许可证来源仅想法旁证） | `elliott_guidelines.py::_throw_over_events`：通道在锚点全部确认时冻结、永不重拟合；事件只取冻结后至第 5 浪终点的 K 线；同根 K 线越线又收回记 `ambiguous_same_bar` 不断言回归；既有终点状态字段原样保留，新序列为附加字段 `throw_over` |
| 8 交替时间/复杂度维度 | 纲领 §4.3 只定义家族（尖锐/横向）与「可 differ in 幅度、时间、复杂度」的维度名，未给时间/复杂度的数值判据；候选仓库（python-taew 的时长统计、SmarterSystems 的细分计数）仅提供「这两个维度业界通常如何量化」的行为参考 | 纲领清洁室 + 披露代理（阈值 1.5 与组件计数均为本仓工程代理，basis 字段明示 `*_proxy`） | `elliott_governance.py::_alternation_dimensions`：附加字段 `alternation_dimensions`（family/time/complexity 三维，状态词表 contrast/similar/unknown/not_applicable），不进 0–4 证据分 |
| 3 延长感知目标 | 关系本身来自 Frost & Prechter 正典（3 浪延长时 5 浪常与 1 浪等长、0.618 为短变体）；SmarterSystems/ElliottWavesEngine（MIT）公开参考文档 `docs/elliott-wave-reference.md` 的目标关系表与之印证，仅作交叉核对，未改动其既有移植面 | 正典清洁室（MIT 文档交叉核对） | `elliott.py::_active_extension_targets`：仅当延长为 `subdivision_confirmed` 时，按对数口径自第 4 浪终点给出等长/0.618 两档 `extension_targets`（附加基，含 basis/reach 过滤）；`amplitude_only` 只给证据行、目标为空；forecast 输出透传该字段 |
| 1 余项 W/X/Y 级别核算 | 纲领 §5.3 自述「W/X/Y 各占父结构低一级、其 A/B/C 低两级」；候选仓库均无组合级别核算可参考 | 纲领清洁室 | `elliott_degree.py::combination_degree_accounting` + `elliott_cross_period.py` 在已证组合上附加 `degree_accounting`：组件本身又是组合时其 A/B/C 将落到低三级，记 `overdepth` 复核证据；只报告、永不拒绝（grammar 仍是唯一硬判据） |

## 未做与理由

- 延长感知目标（3 延长时 5 浪等幅优先等）：目标投影属 forecast 契约
  面，改动面比结构确认大，当轮先把「延长是什么」定准，目标随后
  （后续轮已补齐，见上节）。
- 波浪个性（纲领版）：已以纲领自己的量能定义落地为治理证据分项
  （3 浪单位根均量严格大于 1、5 浪）；广度类个性因输入契约无广度
  数据，仍不可表示。
- 人工标注真值集：无任何外部仓库提供可信的完整数浪标注资产；
  本仓双标冻结流程在位，资产建设属数据工作而非代码移植。
