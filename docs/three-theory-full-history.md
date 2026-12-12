# 全历史网格（2007–2026）：进行中，未完成

## 状态：进行中（2026-12-05 17:25 CST 记录）

- 进度：67 / 150 标的，`observations_evaluated 389`，`ineligible_cutoffs 951`，
  `errors 0`。运行仍在后台继续，未写出最终文件。
- 部分产物：`~/workspace/code-review/truth-full-history.json.partial.json`
  （仅含 coverage / errors / segments 累计计数，无最终结论）。
- **本项未完成。** 完成后需按江恩 A/B 归档的同一模式补：结果摘要进本文档、
  关键数字夹具 + 钉住测试。不要把部分计数当作结论引用。

## 机制（已启动，可复现）

- 命令：`backend/scripts/evaluate_truth_layer_real.py --data <qlib_bin> --archive-sha c8f8a21d87fe3f4a1a084b10d86209f2a5c0951f52236bbaa50562175c2243e3 --start 2007-01-01 --end 2026-12-02 --split 2025-12-31 --stride year --legacy-pooled-baseline --gann-ab --output ~/workspace/code-review/truth-full-history.json`
- 日志：`~/workspace/code-review/truth-full-history.log`；进程 pid 18071（后台）。
- 代码头：工作树提交 `512f4642`（含 FDR 接线，本次运行直接写出 `truth_fdr`，
  不用事后追加）。FDR 接线只加输出键，不改变计数口径，所以计数可与
  85d499d7 重跑（`docs/three-theory-gann-ab.md`）直接比较。
- 样本：固定 150 标的（sample150），与 2025-06+ 窗口同一批标的。

## 网格设计（为什么这样定）

- `--stride year`：每年 12 月末一个截点，2007–2026 共 20 个截点。
  月步进会是 240 个截点，本地跑不动；年步进是本地可行与历史覆盖的折中。
- `--split 2025-12-31`：年步进下 split 必须落在 2025 年末——若取 2026-03-31，
  留后段在年步进里是空的。代价：**留后段只有一个截点（2026-12）**，
  留后结论会很薄，写结论时必须说明。
- `--gann-ab`：全历史 A/B 一并跑，块数随截点数增加，首轮“块不足”的问题
  有望在这轮缓解（20 个截点 vs 16 个，但块口径仍是按截点月聚类，
  块数上限仍有限——若仍不足，需另议口径）。
- `--legacy-pooled-baseline`：与已归档两轮保持同一基线口径。

## 全市场怎么做（本地跑不动）

本地只跑 sample150。48 分片全市场版需 CI 手动触发，参数：
`universe=full`，`start=2007-01-01`，`end=2026-12-02`，
`split=2025-12-31`，`stride=year`。CI 接线已支持手动参数
（见真值工作流），但本次未走 CI（连接器无 dispatch 工具）。

## 时效性：波浪数是换识别器之前的

本次运行用的是语法搜索波浪路径。2026-12-05 用户已下令直接换成
Zigzag 识别器作线上波浪路径（语法模块留库可逆）。替换落地后，
**本轮的波浪格（主表波浪行与 A/B 波浪格）全部过期**，重提波浪准确度
结论前必须重跑；缠论与江恩格不受替换影响。
