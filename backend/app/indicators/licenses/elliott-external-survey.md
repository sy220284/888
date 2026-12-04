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
| 6 过冲事件序列 | **推迟**：需重构 classic_channel_evidence 的冻结通道事件模型，与本轮其余改动耦合风险高，价值排序靠后 |
| 7 三角量能递减 | 清洁室小量补齐：`triangle_volume_evidence` 软证据 |
| 8 交替多维化 | **部分关闭**：治理层交替分项已按家族（尖锐/横向）分类判定；时间/复杂度维度未做，留待后续 |

## 未做与理由

- 延长感知目标（3 延长时 5 浪等幅优先等）：目标投影属 forecast 契约
  面，改动面比结构确认大，本轮先把「延长是什么」定准，目标随后。
- 波浪个性（纲领版）：已以纲领自己的量能定义落地为治理证据分项
  （3 浪单位根均量严格大于 1、5 浪）；广度类个性因输入契约无广度
  数据，仍不可表示。
- 人工标注真值集：无任何外部仓库提供可信的完整数浪标注资产；
  本仓双标冻结流程在位，资产建设属数据工作而非代码移植。
