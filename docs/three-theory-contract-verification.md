# 三理论 Layer 0 契约修复与验收

基线：PR #7 的 `79782e690f2b4a7593037fe227ddaa9aac543be2`。
本次只处理预算收据、行情缺档准入和规则号执行证据，不展开信号库等后续架构工作。

## 复现与结果

用官方交易日历构造确定性的 430 个交易日价格序列；对同一份输入删除中间一个开放交易日。预算对照使用真实波浪语法引擎中的连接浪端点搜索，而非模拟返回。规则检查直接读取真实引擎证据。

| 检查 | 基线 | 修复后 |
| --- | --- | --- |
| 连接浪搜索 | 消耗 512 / 60,000，车道误报耗尽 | 消耗相同，车道未耗尽；`subquery_cap`，`connector:limit=1` |
| 完整日 K | 420 根 | 420 根 |
| 中途缺档 | 剩 117 根，仍计算结构、仍给预测 | 当前 0 根，`not_evaluable`，预测不可用 |
| 当前观察日期 | 2026-11-06 | 无；历史预览截止 2026-05-15 |
| 规则输出 | 8 条均未带规则号 | 8 条均输出规则号 |
| 同截止日三条增量路径 | 三者相等 | 三者相等 |

规则输出为 `CHAN-PEN`、`CHAN-EXIT`、`CHAN-DIVERGENCE`、`GANN-GRID-ADAPTER`、`GANN-ANGULATION`、`GANN-ATR-FAN`、`GANN-1949-SWING`、`GANN-COUNT`。另有全部 hard/definition 规则的运行期 reason 及 AST 引用检查。

归一化结构与预测摘要 SHA-256（每版分别比较前一日后次日、先周线后日线、全新进程）：

- 基线：`9acbb44deb607a9bff8bee96268cec68973dc65aafad8302e2925139b11ff69f`
- 修复后：`959aea7aafc8d377fa0da6a6b1c70301ffb92236980f6279e69204525d9e9b98`

## 可重复运行

从仓库 backend 目录运行：

```sh
uv sync --frozen --extra dev
PYTHONPATH=. uv run python scripts/audit_theory_contracts.py budget
PYTHONPATH=. uv run python scripts/audit_theory_contracts.py gap
PYTHONPATH=. uv run python scripts/audit_theory_contracts.py rules
PYTHONPATH=. uv run python scripts/audit_theory_contracts.py incremental
uv run pytest -q $(find tests -maxdepth 1 -name 'test_*.py' | grep -E '/test_(chan|gann|elliott|theory|three_theories)')
```

要复现旧行为，从基线 checkout 的 backend 目录运行相同脚本的绝对路径，保持 `PYTHONPATH=.` 以加载该 checkout 的算法。

专项回归：641 项通过；前端 TypeScript 检查及三个相关组件文件共 20 项测试通过。完整市场 150 股/全市场耗时门禁、冷启动及 payload 目标未在本次验证中重测。

## 契约说明

- 收据保留原有 budget/spent/exhausted 字段；新增原因及子查询计数，独立子查询触限不再冒充父车道耗尽。
- 日、周、月线统一核验实际日 K 观察轴；确认停牌不会造成缺档，未知缺档停止计算。分钟周期任何不完整的请求会话也停止计算。复权分钟历史预览不采用当前复权因子倒推旧截面。
- 选股结果有明确 evaluable；不可判定的证券退出方向筛选及前向评估。此前没有 evaluable 的旧存证须重新扫描方可用于方向概览。
- 历史预览仅用于查看或重新选择截止日，不作为当前结构、预测或前向账本输入。
