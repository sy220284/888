# 资料完整性核对

核对日期：2026-12-03。这里的“完整”指对应书目或课号有覆盖；图表是否齐全、文件是否可在仓库内直接取得、工程实现是否完整分别记录。

| 对象 | 核验结果 | 存放 / 缺口 |
| --- | --- | --- |
| 缠论 108 课 | 从固定 GitHub 提交获取真实文件，课号 1–108 各一次，所有文件非空。按课阅读目录的 108 个课号与之相符。对论坛 PDF 的文字层核到 108 个课号及最后一课正文 | 入库逐课索引，未复制受保护正文或配图 |
| 缠论配图与答疑 | 固定快照中 108 课 Markdown 引用的 43 个不同本地图像路径均存在；这项检查不证明历史原图全部找回。跟帖不能一概视为作者答疑 | 图和回复随存档链接；关键图例与签名回复仍需逐条核 |
| 艾略特本人原著 | EWI 的合集书目与馆藏 TOC 交叉确认 1938、1939、1946 三部分；Kobo 确有 EPUB 商品 | 没有取得受限合集内页，不能声明已逐页核对其图表或 OCR；不入库全文 |
| Frost / Prechter | EWI 明确提供全书；独立的形态图解可查范围包括推动、倾斜、修正、延长、截短与比率 | 免费账号版未在登录后逐页校对。第三方同名 PDF 不作为原版依据 |
| 江恩 1923 | 馆藏 OCR 可识别扉页、四部目录、终章及印刷第 185 页；切出 1923 年正文范围 | 公版 OCR 和 193 页图文扫描入库。逐页校验页序和压缩版图像，抽看扉页、目录、图表和末页；读细密图表用原始馆藏扫描 |
| 江恩课程汇编 | PDF 共 464 页；目录、几何角章节、九方图内容和末页结束标志可定位 | 课程稿是合订来源；未确认整份再分发授权和单页图质量，保留入口 |
| 江恩 1941 / 1949 | 核到 1941 年 391 页首版重印书目、2016 电子再版及 1949 书目和发行方电子书 | 1941 年首版电子全文未确认；不能用再版代替它做页码、配图或缺章比较 |

## 后续引用与验收

1. 资料引用写作“版本或课号、印刷页或 PDF 页、图号、来源链接”。写明是原著、作者后期补充、后人归纳或工程约定。
2. 原典的规则用原典图例加人工构造的临界例验算。回放要保存信号确认时间，禁止把后续 K 线信息提前到拐点发生时。
3. 每次引入新原文先确认再分发依据；免费阅读、仓库可克隆或仓库代码许可证都不能单独作为原文入库凭证。
4. 本目录不宣称 888 的算法已经覆盖下列理论全部规则或具有预测能力；算法验证应单独记录。对照实现从各理论目录的验收表进入。

## 版本分歧与 GitHub 源码对照

核对日期：2026-12-03。888 代码固定到 [PR #7 审阅快照 091ffad](https://github.com/sy220284/888/commit/091ffad6c67501463697fab091c52884077049a9)。第三方代码沿用这个快照的明确引用版本；额外项目仅作反例和互证。比的是条件、数据粒度与返回结果，不以项目 README、函数名、标签或星数作为实现证据。下文原典规则按证据核定；表中的实现口径均为并行实测候选，**尚未决定产品默认值**。“现状”只指固定提交里的行为。此文档不修改 PR #7 的运行代码。

### 三套理论的保留版本

| 理论 | 实测候选 | 保留的兼容版、基线和研究项 |
| --- | --- | --- |
| 缠论 | `cl-888-author-20070918-v1`：作者 9 月 18 日新笔，以原始 K 线两端间隔判笔；线段按第 67/71/78/81 课；中枢和三类点按第 17/18/20 课，在严格次级结构上判断；第 29 课的回拉和转折口径独立。 | 第 62/77 课老笔仅供历史对照；工程 81/106 选项按上游现状保留旧结果，不把它们重命名为作者新笔。 |
| 艾略特波浪 | `ew-elliott-1946-research` 复现 1946《自然法则》明载规则；`ew-888-cash-v1` 用 Frost/Prechter、EWI 的现代现货规则，按严格百分比比较第 3 浪、将 1/4 恰触排除列为工程约定。两者分别验父位与细分。 | 保留 1938、1939 的原著复现记录，PR #7 现行用作基线。先导细分、罕见形态和扩张终结按各版本证据单列。几何候选和确认结构分开。 |
| 江恩 | `gann-888-stock-v1`：九方原图固定 `m402-spiral-v1`（1–361）；扇形显式采用 M p.123 的价格／时间比；只有 GA-29/30 自然日方正使用含锚日计数；股票趋势图按 W 1949 版本单列。 | M p.125 同名角另列斜率；现代平方根轮盘独立，保留现有结果但不得标作整数原图；GrM-12 商品课与股票 1949 的两套状态图分别标来源；1941 年首版缺证据不启用。 |

版本切换必须随结果记录，旧结果保持原版本。同一个分析结果不得为配合行情临时换笔法、浪规则、图表旋向或时间轴。是否对齐理论、规则是否真正接入、行情上是否有预测价值，分开判断。

### 缠论

| 分歧 | 原典与核对口径 | 888 PR #7 实际代码 | GitHub 参考实际行为 |
| --- | --- | --- | --- |
| C-V01 老笔、新笔、81 / 106 | [第 62 课](https://mychan.cn/yuanwen/62.html)、[第 77 课](https://mychan.cn/yuanwen/77.html)的老笔要求合成分型间有独立 K 线；[作者 2007-09-18 补充](https://chzhshch.org/2007/09/18/0697-%E9%A3%8E%E7%81%BE/)要求处理后分型不共用，两端极值的原始 K 线之间至少 3 根，不含端点。后期明文及老笔各自保留复现，默认待实测。 | [服务默认 81 并调用上游](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/services/three_theories.py#L172-L216)；[chan-lun-core 1.2.6 成笔](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/bi.py#L179-L197)的 81 以合成端点索引差 ≥4 判，间距类似老笔但全部条件不同；106 索引差 ≥3 且要触 MA5，不等于作者新笔。 | [Vespa 默认严格并计跳空](https://github.com/Vespa314/chan.py/blob/7d123abd085e00a2949667d5fe6abfe4f6c934d7/Bi/BiConfig.py#L5-L13)；[跨度代码](https://github.com/Vespa314/chan.py/blob/7d123abd085e00a2949667d5fe6abfe4f6c934d7/Bi/BiList.py#L149-L185)严格 ≥4，宽松以合成组间的原始根数辅助，不等于按原始极值索引直接计。CZSC v1.0.2 [默认长度 6](https://github.com/waditu/czsc/blob/5d350a943d6b1935561765fed5467c234973d121/crates/czsc-core/src/analyze/mod.rs#L83-L85)，[按处理后整个窗口和分型端区间检查](https://github.com/waditu/czsc/blob/5d350a943d6b1935561765fed5467c234973d121/crates/czsc-core/src/analyze/utils.rs#L343-L421)。 |
| C-V02 第二种线段破坏 | [第 67](https://mychan.cn/yuanwen/67.html)、[71](https://mychan.cn/yuanwen/71.html)、[78](https://mychan.cn/yuanwen/78.html)、[81](https://mychan.cn/yuanwen/81.html)合读。按首两个特征元素是否有缺口区分两类，第二种查反向特征序列及其包含。单笔穿越、缺右侧证据先保留候选。 | 上游 [xd.py 352–440](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/xd.py#L352-L440)有两类、反向序列和附加上下文判断；有入口不能替代逐图一致。 | [Vespa EigenFX](https://github.com/Vespa314/chan.py/blob/7d123abd085e00a2949667d5fe6abfe4f6c934d7/Seg/EigenFX.py#L82-L107)实际查缺口及后续特征序列，可独立交叉复核。 |
| C-V03 中枢闭区间、外围触及与递归 | [第 20 课](https://blog.sina.com.cn/s/blog_486e105c010007zw.html)区分核心和外围；外围触边是扩张证据，不用两个外围直接冒充已构造的高一级中枢。[第 84 课](https://mychan.cn/yuanwen/84.html)分线段启动与逐级递推。闭区间零宽保留为显式退化状态，能否参与信号另校。 | [上游 zs.py](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/zs.py#L157-L207)外围触边可报扩张关系，常规构造要求正宽，扩张构造另有外围回退。工作台逐级分解始于已完成线段，严格走势确认还需另取证据。 | [Vespa ZSList](https://github.com/Vespa314/chan.py/blob/7d123abd085e00a2949667d5fe6abfe4f6c934d7/ZS/ZSList.py#L73-L89)要求正宽；[CZSC get_zs_seq](https://github.com/waditu/czsc/blob/5d350a943d6b1935561765fed5467c234973d121/crates/czsc-core/src/analyze/utils.rs#L31-L52)是笔组中枢，不替代完成走势递推。 |
| C-V04 三买三卖相等与力度 | [第 20 课](https://blog.sina.com.cn/s/blog_486e105c010007zw.html)：完成的次级别首次回试，低点 ≥ ZG 为三买，高点 ≤ ZD 为三卖；触边可成立，正式几何条件不附加笔级力度比。 | 上游 [legacy 笔级入口](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/bs.py#L71-L102)以笔端点并要求力度比 >1，仅列候选；[独立 third.py](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/third.py#L69-L101)用完整极值与等号，工作台严格入口未直接调用。 | [Vespa BSP 检查](https://github.com/Vespa314/chan.py/blob/7d123abd085e00a2949667d5fe6abfe4f6c934d7/BuySellPoint/BSPointList.py#L418-L424)不将触边算重新进入；周边中枢和配置条件另计。 |
| C-V05 背驰后 DD/GG 与严格区间套 | [第 29 课](https://blog.sina.com.cn/s/blog_486e105c010008la.html)下跌趋势背驰看末中枢 DD，上涨取镜像 GG；到外围、到核心、后继结构完成是不同证据，盘整背驰不套用。 | [上游 turn.py](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/turn.py#L104-L165)有边界助手；[PR 严格入口](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/chan_strict.py#L52-L115)接受外部已确认走势，默认结构校核、可选 `travel`，未直接调用该回拉助手。 | 已核 Vespa/CZSC 仅作相关几何或信号对照，不能据此宣称已核全第 29 课三个结局。 |

- 上游同一版的零宽行为不同：[普通中枢](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/zs.py#L257-L268)新建要求正宽，[严格谱系](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/lineage.py#L153-L184)保留闭区间几何，[严格背驰](https://github.com/lushi78778/chan-lun/blob/e7492dae75b69e2a6b0a97c039d1d8da51229129/src/chan/strict.py#L253-L272)零宽时报证据不足。三个判断分开。
- [chanlun-pro 配置接口](https://github.com/yijixiuxin/chanlun-pro/blob/9ad0cac4db386ef7c4aacfa7eeb7417ab860b206/src/chanlun/cl_interface.py#L43-L46)有新、旧、简单、顶底四个标签；[按平台加载引擎](https://github.com/yijixiuxin/chanlun-pro/blob/9ad0cac4db386ef7c4aacfa7eeb7417ab860b206/src/chanlun/cl.py#L29-L41)的入口不能证明每项公式，故不代入定版。

### 艾略特波浪

| 分歧 | 原典与核对口径 | 888 PR #7 实际代码 |
| --- | --- | --- |
| E-V01 3 浪最短用什么尺度 | [EWI 动机浪](https://www.elliottwave.com/waveopedia/motive-waves/)明示以百分比至少严格超过 1、5 之一；统一用正起始报价计算百分比，点数另报。 | [_shape 98–106](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L98-L106)是点差且允许并列最短。实跑 100→120→110→132→121→151 得“五浪推动”；百分比分别为 20%、20%、24.79%，按该候选应拒绝。 |
| E-V02 2/4 全回撤、1/4 触线及截短 | [EWI 推动](https://www.elliottwave.com/waveopedia/impulse/)与[截短](https://www.elliottwave.com/waveopedia/truncation/)：反作用浪 2/4 不得全回撤；现货 1/4 恰触按 888 保守工程口径拒绝，以完整高低极值判。截短要验证第五自身合格五段，恰好齐平、实际短于及盘中越前高但正统端点落回分列。 | [几何分支](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L90-L110)1/4 恰触已排，主要比较选出来的枢轴；[细分图](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L212-L246)查未使用的中间枢轴，不是逐根 OHLC 极值。 [截短升级](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L349-L365)第五直接细分通过才升级，但相等仍并入，深层与盘中边界需另验。 |
| E-V03 倾斜：先导、终结和扩张 | [EWI 倾斜](https://www.elliottwave.com/waveopedia/elliott-wave-pattern-diagonals/)：先导在推动 1 或锯齿 A，末倾斜在推动 5 或修正的末 C；先导按 5–3–5–3–5 与五组三浪分别核验，终结走五组三浪，核两条楔线与 1/4 重叠。扩张终结的争议图不确认；自动模板的限制标工程约定。 | [几何](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L98-L110)凭 1/3/5 长度次序和重叠出候选，未用真实两边线、2/4 长度全校验；[细分](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L249-L275)借 1/A、5/C 标签和模板，父形态检查仍不完整。 |
| E-V04 锯齿 vs 平台、B 90% 与 C | [EWI 锯齿](https://www.elliottwave.com/waveopedia/zigzags/)、[平台](https://www.elliottwave.com/waveopedia/flats/)先认 5–3–5 / 3–3–5。90% 是 888 普通平台自动子型的阈值，不是锯齿硬上限；扩大、顺势还取 B 相对起点、C 相对 A 末端，短 C 单列。 | [_shape 71–88](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L71-L88)把 B<90% 当锯齿入口，B≥90% 走平台，普通平台另有 C 在 A 末端±25% 窗。100→80→98→84 会报普通平台；按该候选短 C 且 B 未越起点不能确认普通子型。 |
| E-V05 三角的浪位、形态和 E 边界 | [EWI 三角](https://www.elliottwave.com/waveopedia/triangles/)核 4、B、最终 X 或组合末项，分别处理收敛、障碍、扩张和运行型。E 越 A–C 边线本身不直接否定；查净修正、有效边线与子浪。1946 原著的更窄用法保留在历史版。 | [端点分支](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L98-L111)只有收敛、扩张端点条件，不识别障碍或运行型，未全验净修正和父位。实跑 [100,84,97,88,97,91] 障碍不出结果；反向净移动的 [100,120,80,118,90,95] 却能报收敛。 |
| E-V06 多重锯齿 vs 双三/三三 | [EWI 组合](https://www.elliottwave.com/waveopedia/combinations/)区分组件类型，分别识别 W/X/Y（和 X/Z），X 自己也要有修正依据；三角放合法位置，不能仅因净斜率或可见段数贴组合标签。三三属于罕见研究情景。 | [组合 114–135](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L114-L135)用单腿 X 串接 ABC 及可选末三角，未分别标多重锯齿。[跨周期](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott_top_down.py#L38-L77)是方向与价格窗匹配，尚非同一条父子浪树。 |
| E-V07 延长、历史变体和主备数 | 1938／1939／1946 的延长、失败和三角表述按原版定位，见[波浪框架第 7 节](elliott/framework.md)。[EWI 延长](https://www.elliottwave.com/waveopedia/extension/)重视内部推动细分。1.618、交替、通道和个性用于辅助，不能凭幅度称为已确认延长。主备并列无唯一主数。 | [幅度判据](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L151-L158)直接借 SmarterSystems 的对数幅度和 1.618，属于旁证；[搜索/排序](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/elliott.py#L299-L377)有限候选，不证明其他数法不存在。 |

| 固定参考项目 | 实际使用的规则版本 |
| --- | --- |
| Vibe-Trading 7ee39fc | [例程 208–242](https://github.com/HKUDS/Vibe-Trading/blob/7ee39fc034287a390dc6e5da4b6095f779660f2b/agent/src/skills/elliott-wave/example_signal_engine.py#L208-L242)为点数最短、允许并列最短、现货触线拒绝，并以时长与 Fib 过滤，是它自己的筛选版。[拐点确认](https://github.com/HKUDS/Vibe-Trading/blob/7ee39fc034287a390dc6e5da4b6095f779660f2b/agent/src/skills/elliott-wave/example_signal_engine.py#L54-L95)可借，筛选阈值不纳入 EWI 硬规则。 |
| NexusHero 21173af | [推动](https://github.com/NexusHero/ElliotWaveAnalyzer/blob/21173af89fc8ead7d7c016c01f50476f8489e8b6/backend/src/ElliotWaveAnalyzer.Api/Application/ElliottRuleChecker.cs#L33-L81)是点差、并列通过；[平台](https://github.com/NexusHero/ElliotWaveAnalyzer/blob/21173af89fc8ead7d7c016c01f50476f8489e8b6/backend/src/ElliotWaveAnalyzer.Api/Application/FlatRuleChecker.cs#L13-L77) B≥90%、扩大门槛 B>105%；[三角](https://github.com/NexusHero/ElliotWaveAnalyzer/blob/21173af89fc8ead7d7c016c01f50476f8489e8b6/backend/src/ElliotWaveAnalyzer.Api/Application/TriangleRuleChecker.cs#L20-L48)仅收敛；[递归语法](https://github.com/NexusHero/ElliotWaveAnalyzer/blob/21173af89fc8ead7d7c016c01f50476f8489e8b6/backend/src/ElliotWaveAnalyzer.Api/Application/WaveGrammarParser.cs#L101-L132)可借框架，不视为完整组合语法。 |
| SmarterSystems ddfc230 | [倾斜](https://github.com/SmarterSystems/ElliottWavesEngine/blob/ddfc230e4ccf07ca814664b302bd07cb6314f720/SmarterSystems.ElliottWaves.Analyzer/Analysis/SubWaveDetector.cs#L1496-L1535)按 1/A 或 5/C 标签、用对数长度；[五浪](https://github.com/SmarterSystems/ElliottWavesEngine/blob/ddfc230e4ccf07ca814664b302bd07cb6314f720/SmarterSystems.ElliottWaves.Analyzer/Analysis/SubWaveDetector.cs#L1642-L1683)第 3 最短用容差和对数，5 不超过 3 就标截短；[延长](https://github.com/SmarterSystems/ElliottWavesEngine/blob/ddfc230e4ccf07ca814664b302bd07cb6314f720/SmarterSystems.ElliottWaves.Analyzer/Analysis/WaveMath.cs#L34-L58)对数+1.618。适合做候选或幅度旁证。 |
| alessioricco 95c1d24 | [ElliottWaveFindPattern 几何条件](https://github.com/alessioricco/ElliottWaves/blob/95c1d2446c5ff3a079c34432a8854a20574e569e/elliottwaves.py#L111-L178)混合时间序号与价格做欧式长度，拒绝 1/4 触线且第 5 必须创新高；只作扫描流程对照。 |

### 江恩

| 分歧 | 原典与核对口径 | 888 PR #7 实际代码 | GitHub 参考实际行为 |
| --- | --- | --- | --- |
| G-V01 九方：原图还是根式 | [讲义印页 402 / PDF 405](https://www.investmenttheory.org/uploads/3/4/8/2/34825752/wdgannbook.pdf#page=405)：中心 1，向左到 2 后沿左、上、右、下递增；右为正 x、上为正 y，73=(4,−4)，352=(0,−9)。按图校定，原图的 75/353 异文见[印页 65](https://www.investmenttheory.org/uploads/3/4/8/2/34825752/wdgannbook.pdf#page=68)，两者实际都不在被描述的射线上。PDF 406 的列式 9×9（中心 41）和 PDF 408 的列式 19×19（中心 181）分别建档。 | [gann.py 13–27](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/gann.py#L13-L27)：`(√P±θ/180)²`，没有离散格位；P=73、45° 上方为 77.3345018727。归入现代根式版。 | 附加项目的格位与根式有实际分歧，见下文源文件。WaveCycle 与 Open-Alpha 两个主参考不能作为中心螺旋的历史证据。 |
| G-V02 同名 2×1 | [M 印页 123](https://www.investmenttheory.org/uploads/3/4/8/2/34825752/wdgannbook.pdf#page=126)为 2 价／1 时；[印页 125](https://www.investmenttheory.org/uploads/3/4/8/2/34825752/wdgannbook.pdf#page=128)把它写作每格半点。两种写法分列候选并显式记录斜率；计算以斜率与单位为准，不靠名称或屏幕角。 | [gann.py 8–32](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/gann.py#L8-L32) 斜率是价格／时间，2×1 快线与 m123 一致；测得 scale=1 时斜率 2。用户选尺度或自动尺度是工程约定，未提供 m125 标识。 | [WaveCycle 扇形实现](https://github.com/YShiLMu/WaveCycle-BigA/blob/b08d57dfdd8ac8a9a3e30df58a1e17ff9d9cb323/scripts/ew_chart.py#L410-L422)也是 2×1 较陡，[标尺度](https://github.com/YShiLMu/WaveCycle-BigA/blob/b08d57dfdd8ac8a9a3e30df58a1e17ff9d9cb323/scripts/ew_chart.py#L821-L832)却按价格区间预设，和 888 不同。[Open-Alpha Study 447](https://github.com/Guillain-RDCDE/Open-Alpha-Lab/blob/08970c36627b357dc35c0b7160fc5d8aac9190bb/studies/447-gann-angles/gann_angles/strategy.py#L78-L129)用固定日价坡度的 1×1 测试，不裁定 2×1 命名；[888 移植](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/gann_angle_study.py#L181-L205)前 60% 校准、后 40% 检验。 |
| G-V03 时间轴与时价平方 | [GA-29/30](https://www.ganngrids.com/__static/cad49e14ae74c1e3f140c1a941a1e0d3/w-d-gannmasterstockmarketcourse.pdf#page=150)高、低、区间差是不同算式。自然日方正的道指示例保留含起点口径；一般偏移按 N 个单位，两者不混。保留原目标日和映射交易日，固定周期与周年按各自历法记录。 | [gann.py 33–38、148–168、184–227](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/gann.py#L148-L227)区分普通自然日、开市日、K 线；回放将休市日向后映射；GA 自然日用 N−1，其余轴用 N 格，窗口另带价格越界日，但没有剔除越界后的投射。原码测试：2024-01-02 的 7 单位一般偏移至 01-09，GA 自然日方正至 01-08。 | WaveCycle 的[时间规则](https://github.com/YShiLMu/WaveCycle-BigA/blob/b08d57dfdd8ac8a9a3e30df58a1e17ff9d9cb323/references/gann.md#L39-L52)是离线研究配置；此前源码范围未见该知识条款对应的完整 GA-29/30 三式计算。Open-Alpha 回测主要用 1×1 收盘相对位置，不能替代三个时间轴或 GA 三式。 |
| G-V04 趋势图 | 股票用 [1949《华尔街四十五年》第 VII 章](https://przboard.com/free-trading-books/files/45-years-in-wall-street.pdf)的三日图和九点图，作为不同图法；商品用 [GrM-12 p.51](https://www.ganngrids.com/__static/2b536c0c314d2829b2ca9a708a53e0f2/w-d-gannmastercommoditiescourse.pdf#page=54)，起始三日上升需更高的高点和低点、其后有独立反转和宽幅快速反转规定。 | [gann.py 250–280](https://github.com/sy220284/888/blob/091ffad6c67501463697fab091c52884077049a9/backend/app/indicators/gann.py#L250-L280)是 GrM-12 的简化工程状态机；高点递升、低点始终相同仍能确认上方 3 日跑段，无严格初始双条件；不存在 W 的独立九点反向阈值。这些都不标为已实现原版。 | WaveCycle 是波浪与江恩角线工具的组合；Open-Alpha 是固定 1×1 日线模型；已核代码入口没有替代 GrM-12 或 W 九点图。 |

- **九方另外三个源码口径：** [lemondreams d554856](https://github.com/lemondreams/gann-square-of-nine/blob/d5548561148cb027d5d1c8b2704505997d1608e3/index.html#L215-L243)数组实际向左起步，与 M 图一致，代码注释的方向描述不作证据；[anki1007 83434c6](https://github.com/anki1007/gann/blob/83434c637f356102f819c3f19bed2661f3865c36/index.html#L269-L296)同时给根式和整数格，整数格的 2 在右侧，属于镜像；[NQ-stats-MX 250ffc1](https://github.com/NQ-stats-MX/gann-natural-squares-levels/blob/250ffc1e6a10b9ce2a903ec56b80b5901173a2bb/natural_squares.pine#L40-L51)是现代根式及价格归一化。前两个项目只作行为对照，未确认可移植许可。
- **主图层及预测有效性：** 主十二、六角、原图外围日期环、主尺套放目前不认定已接入。几何或日期算得对，只算结构验收；Open-Alpha [同一规则的四资产对照](https://github.com/Guillain-RDCDE/Open-Alpha-Lab/blob/08970c36627b357dc35c0b7160fc5d8aac9190bb/studies/447-gann-angles/docs/results.md#L23-L41)和 888 固定窗口留后设计，各自有样本与口径限制。

### 合入业务代码前的验收顺序

1. **先锁会造成结果相反的条件。** 成笔回放包括处理后中心相隔三根但原始极值之间确有三根的案例；三买等号与低一跳分别判；波浪以第 3 浪点差合格但百分比不合格为对照；江恩原图一律先验 73/352 和两个邻格，根式不参与原图测试。
2. **再接确认层。** 缠论将笔级候选和完整次级走势确认分开；波浪先校父位/子浪再贴形态，同根高低顺序不明不假设；江恩原始时间目标、可观察交易日、区间失效和执行假设分别记录。
3. **最后验证实际行情。** 对公开原图与真实行情使用固定锚、精度和时点，分别报告规则是否复现、候选是否可用、样本外有没有增益。以上复算只验证代码在所列输入上的分歧，没有跑完整应用测试，也没有修改业务实现。

### 并行实测与定版门槛

当前状态：**保留各版本，待实测；此处只有测试方案，没有真实行情定版结论。** 已校清的原文或原图错误仍按证据纠正；不能因某个近似模型的样本外表现更好，就把它重新标成原著规则。

| 要固定的内容 | 验收要求 |
| --- | --- |
| 比较对象 | **缠论**对照 62/77 老笔、9 月 18 日新笔、同一提交的 81/106 行为；**波浪**对照可证的 1946 原著候选、现代 EWI 现货候选和 PR #7 基线；**江恩**整数原图先做格位等值测试，根式价格投影另做价格水平测试。只有输出同类、锚点和量纲一致时才比较效果，不能把整数格号与连续目标价直接比优劣。 |
| 冻结输入 | 固定标的池、区间、周期、交易所历及其当时可见版本、OHLCV 来源、价格精度、原价/复权和除权信息、数据指纹、代码提交及参数。先按趋势/震荡、不同周期、跳空/停牌等分层，确认日后才可见的行情不进入该截面。校准段和检验段按时间分开；曾用来调参的样本不能再充当新验证。 |
| 标注与因果 | 标注保留**事件发生、首次可确认、失效**三类时间，并允许不同合法解释和人工分歧。算法按同一截止时间输入前缀逐步重放；同时用同截止时间批量重算，成熟结果应一致。边界、同根高低次序未知、缺量或缺数据都必须分状态；未知既不计正确也不静默删样本。 |
| 覆盖和误差 | 先过原典身份与边界夹具，再报告覆盖率、错误确认和漏报、确认延迟、失效率、缺证/并列率与各分层样本数。预测层另报目标窗口命中、区间宽度、次数与对照基线；财务表现若另做模拟，才另计可成交性、费用与滑点。取消或未到期窗口分开计，同时保留全部曾发布预测的分母与失效数量，禁止事后只统计仍有效的窗口。 |
| 何时改默认 | 确认前预先登记主指标、容许的确认延迟、最低样本和分层覆盖，并出具逐版本的同样本结果。不通过原典硬规则的结果不得挂对应原著标签；存在前视、无法重放或只在少数分层占优时不改默认。样本不足、结果接近或不同场景各有优势，继续并列保留，并注明各自适用范围。 |

补测优先顺序：**缠论**做同一端点在合成与原始间距上产生分歧、零宽交集是否被误当成信号；**波浪**做百分比/点差判定分叉、恰触/段内越界和原著/现代三角位置；**江恩**做原图坐标及邻格、同名 2×1、同一锚的含锚/不含锚计数，以及越界后不再发出有效窗口。
