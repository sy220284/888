# 888 波浪功能交付验收

本记录区分三件事：**可用功能、固定样本的可重复验证、尚未获准的生产发布**。
波浪标签是受规则约束的解释，不是收益概率。这里没有合并、部署或改变发布条件。

## 代码级对照与交付边界

| 层 | 参照或交叉审阅 | 888 实现与验收 |
|---|---|---|
| 摆动发现、确认时间 | [LuxAlgo 图例](https://www.tradingview.com/script/KvrhsPTp-Elliott-Wave-LuxAlgo/) 展示完成后可能失效；[Radar 源码](https://github.com/casoon/pine-scripts/blob/main/indicators/market_structure/elliott_wave_radar/elliott_wave_radar.pine) 把主级与子级窗口分开 | [elliott.py](../backend/app/indicators/elliott.py) 共享因果拐点；[elliott_paths.py](../backend/app/indicators/elliott_paths.py) 与 [elliott_coarse.py](../backend/app/indicators/elliott_coarse.py) 对实际 OHLC 核查每一腿。不把原拐点日期当成首次确认日；跨小拐点的粗形状不等于细分通过。 |
| 浪型硬规则、细分、浪级 | [WaveCycle-BigA 的规则检查](https://github.com/YShiLMu/WaveCycle-BigA/blob/main/scripts/rule_check.py) 复核端点数值；[SmarterSystems 规格](https://github.com/SmarterSystems/ElliottWavesEngine/blob/main/docs/specification.md) 从窗口极值前向推演 | [elliott_grammar.py](../backend/app/indicators/elliott_grammar.py) 是统一判定源；普通推进、倾斜、锯齿、平台、三角与组合按各自文法走。延长、失败浪及父位仍由相应证据确认。形状、直接细分、递归证明分开，不用窗口极值替代独立确认，也不把有界搜索宣称为穷尽。 |
| 主备、目标、失效 | [NexusHero 的主备与记录](https://github.com/NexusHero/ElliotWaveAnalyzer/blob/main/CHANGELOG.md) 和 [Radar 无有效数浪分支](https://github.com/casoon/pine-scripts/blob/main/indicators/market_structure/elliott_wave_radar/elliott_wave_radar.pine) | [管线](../backend/app/indicators/elliott.py)、[治理](../backend/app/indicators/elliott_governance.py) 与 [前向证据](../backend/app/indicators/theory_forecasts.py) 分离。A/B 内部结构未明时，深回撤但未越过 A 起点的 B 可同时留下锯齿与平台假设；满足平台深度但 B 确认越过 A 起点时不冒认锯齿。只画通过实际 OHLC 和确认门槛的候选；证据打平不投票。 |
| 日周月一致性、分钟与档案 | 用同一市场代码和逐前缀截点分别验证，不用其他项目的独立行情替代相同输入 | [精确端点联立](../backend/app/indicators/elliott_cross_period.py)、[统一行情入口](../backend/app/services/three_theories.py)。不拿同价歧义当唯一日线端点，不跨缺档推断，不用未收盘 K 线冒充完成。分钟保留本身的可见粒度；不补写历史供应商真实到达版本。 |
| 回放、导出、界面 | 对照 NexusHero 的目标/失效追踪，仍以标的的实际可见 OHLC 为准 | [生命周期 v4](../backend/app/indicators/elliott_lifecycle.py)、[研究导出](../backend/app/services/engine_jobs/theory_scan.py)、[研究报告](../frontend/src/custom/tivelo/Report.tsx)。只检查上一个观察截面已经给出的目标，每个候选和价位仅计一次；后发布的目标不能倒填。达标和破失效位同一 K 线记「先后不明」，不计为确定达标。旧制品仍可阅读；新制品从 ZIP 明细追溯到触及日与首次知道日。计数按情景和目标价位，不是交易次数或收益。 |

## 本轮冻结行情证据

- 27 张沪深京日、周、月线冻结尾段图：17 个锯齿价格几何正例中，基础候选精确匹配 6 个，
  加独立粗浪视图共 12 个，与改前一致；10 个否定或待确认标签未被误匹配为指定的锯齿。
- 上述图的最后六个前缀共 162 截面。10 个截面的活动候选变化：四个保留原本并列、补见合法备选；
  六个剔除未通过实际区间门槛的 C 浪，剩结构观察，不新增方向票。没有已经直接细分通过的候选消失。
- 按锁定的行情归档 SHA-256 复跑三个单人标注样本，每案 16 个截面：
  原有粗浪搜索精确匹配 26/48、可选区间 22/48，改前改后一致；
  基础自动列表和完整浪树均为 0/48。不得用同价邻点、晚确认或降低规则来填这些未通过项。
- 合成正反例覆盖深浅/越界 B 浪双向镜像、不能提前确认、目标去重、同根顺序未知、
  确认后才新增的目标、缺失轨迹与失效后触价；这些不计入市场标注准确率。

## 可重复的验证入口

从仓库根目录运行（冻结依赖，机器上先按 CONTRIBUTING 安装依赖）：

```sh
cd backend
uv run --frozen pytest -q tests/test_elliott* tests/test_theory_ai* tests/test_three_theories* \
  tests/test_theory_truth* tests/test_theory_forecast_trigger.py tests/test_theory_market_benchmark.py \
  tests/test_engine_jobs.py::test_native_theory_scan_uses_snapshot_and_verified_export
uv run --frozen pytest -q tests/test_tsp_cli_contract.py tests/test_theory_closure_contracts.py \
  tests/test_theory_minute.py tests/test_theory_review_closure.py
```

前端使用 `pnpm exec vitest run`、`pnpm exec tsc --noEmit` 与 `pnpm exec vite build`。
真实档案取得方式见 [固定归档 action](../.github/actions/pinned-theory-market/action.yml)，
人工刻度和复跑方式见 [真实走势手标复盘](three-theory-manual-replay.md)。

## 发布门槛

功能工程验收不替代 [三理论正式验收矩阵](three-theories-acceptance.md)。真值尚缺独立双标的完整浪树、
真实到达版本和充足的分钟/跨周期正样本；固定样本不能外推成市场识别率。
生产全量性能门槛保留，GitHub 检查必须采用当前提交结果，不能用旧版绿灯。未通过这些门槛不应发布为
全市场自动确认或交易信号，也不因此将 PR #7 的其他理论视为验收通过。
