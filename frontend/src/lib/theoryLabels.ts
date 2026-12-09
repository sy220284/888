// 三理论展示文案的单一映射处。
//
// 后端与 API 的内部枚举、字段名和存储值保持不变；凡是面向用户展示的
// 理论术语（浪级、浪型子型、买卖点、江恩证据状态等）都从这里取中文
// 或通用记号（1–5 / A–E / W·X·Y / 1×1 等）文案，避免英文枚举直达界面。
// 未知的新枚举按既有惯例回退为原值，保证后端先行扩展时界面不空白。

// ---------- 共享 ----------

const periodNames: Record<string, string> = {
  day: '日线', week: '周线', month: '月线', minute: '分钟线',
}
export function periodName(period: string): string {
  return periodNames[period] ?? period
}

const priceBasisNames: Record<string, string> = {
  raw: '不复权', qfq: '前复权', hfq: '后复权',
}
export function priceBasisName(basis: string): string {
  return priceBasisNames[basis] ?? basis
}

const directionNames: Record<string, string> = {
  up: '上行', down: '下行',
}
export function directionName(direction: string): string {
  return directionNames[direction] ?? direction
}

const coverageNames: Record<string, string> = {
  checked: '已核验', unverified: '待核验',
  truncated_at_missing_session: '缺档截断', complete: '完整',
}
export function coverageName(coverage: string): string {
  return coverageNames[coverage] ?? coverage
}

const moveKindNames: Record<string, string> = {
  up: '上涨', down: '下跌', consolidation: '盘整', incomplete: '未形成',
}
export function moveKindName(kind: string): string {
  return moveKindNames[kind] ?? kind
}

// 预测候选的证据等级（scope）：分数与等级都不是概率。
const forecastScopeNames: Record<string, string> = {
  continuation_proxy: '延续参考', structure_watch: '仅观察', active_conditional: '进行中条件',
  trend_state_proxy: '趋势状态参考', geometry_level_only: '几何参考', observed_pen_candidate: '笔级候选',
}
export function forecastScopeName(scope: string): string {
  if (scope.startsWith('conditional_f1_')) return `F1 条件确认（${scope.slice('conditional_f1_'.length)}）`
  return forecastScopeNames[scope] ?? scope
}

// 江恩时间窗家族：固定周期 / 时价方正 / 周年。
export function gannTimeFamily(method: string): 'fixed_cycle' | 'price_time' | 'anniversary' {
  if (method.startsWith('price_time_')) return 'price_time'
  if (method.startsWith('anniversary_')) return 'anniversary'
  return 'fixed_cycle'
}
const gannTimeFamilyNames: Record<string, string> = {
  fixed_cycle: '固定周期', price_time: '时价方正', anniversary: '周年',
}
export function gannTimeFamilyName(family: string): string {
  return gannTimeFamilyNames[family] ?? family
}

// 三理论预测方法的展示名（缠论递归点、波浪进行中浪、江恩时间/方正）。
const forecastMethodNames: Record<string, string> = {
  f1_first_points: '递归一类点候选', f1_second_points: '递归二类点候选', f1_third_points: '递归三类点候选',
  pen_continuation: '笔方向延续参考', active_3: '进行中第三浪', active_4: '进行中第四浪', active_5: '进行中第五浪', active_C: '进行中C浪',
  main_structural_break_direction: '主趋势结构突破', main_direction: '主摆动方向', minor_structural_break_direction: '次趋势结构突破', minor_direction: '次摆动方向',
  fixed_cycle: '固定周期', price_time_high: '高点方正', price_time_low: '低点方正', price_time_range: '价差方正',
  anniversary_calendar_years: '周年', anniversary_calendar_months: '月周年', anniversary_calendar_days: '日周年',
}
export function forecastMethodName(method: string): string {
  return forecastMethodNames[method] ?? (method.startsWith('pen_point_') ? '笔级买卖点 ' + method.slice(10) : method)
}

// ---------- 波浪理论 ----------

// 浪型家族：内部代码 I/L/E/Z/F/T/MZ/CMB 不变，展示用中文浪型名。
const elliottFamilyNames: Record<string, string> = {
  I: '推动', L: '领先倾斜', E: '终结倾斜', Z: '锯齿', F: '平台', T: '三角', MZ: '多重锯齿', CMB: '横向组合',
}
export function elliottFamilyName(family: string): string {
  return elliottFamilyNames[family] ?? family
}

// 浪型子型：平台型有自有子型名，其余家族共用形态子型名。
const elliottFlatSubtypeNames: Record<string, string> = {
  regular: '普通', expanded: '扩张', running: '顺势', unresolved: '子型待定',
}
const elliottSubtypeNames: Record<string, string> = {
  regular: '常规', expanded: '扩张', running: '顺势', unresolved: '子型待定',
  contracting: '收敛', expanding: '扩张', barrier: '屏障',
  touch: '第 5 浪触及第 3 浪终点', short: '截短（第 5 浪未越第 3 浪终点）', short_C: 'C 浪偏短',
  double: '双重', triple: '三重', terminal_extreme_differs: '终点极值待核',
}
export function elliottSubtypeName(family: string, subtype: string): string {
  if (family === 'F') return elliottFlatSubtypeNames[subtype] ?? subtype
  return elliottSubtypeNames[subtype] ?? subtype
}

const elliottGrammarStatusNames: Record<string, string> = {
  recursive_pass: '可观测递归语法通过', leaf_grain: '最细粒度价格结构',
  scale_geometry: '多尺度几何 · 细浪待证', review_only: '研究待核',
  geometry_pass: '几何通过', confirmed: '已确认', insufficient: '证据不足', invalid: '规则不符',
}
export function elliottGrammarStatusName(status: string): string {
  return elliottGrammarStatusNames[status] ?? status
}

const elliottCompoundNames: Record<string, string> = {
  zigzag_double: '双锯齿', zigzag_triple: '三锯齿', combination_double: '双重联合', combination_triple: '三重联合',
}
export function elliottCompoundName(structureId: string): string | undefined {
  return elliottCompoundNames[structureId]
}

// 九级浪级：与后端 elliott_degree 的中文名一致（后端同时下发 name_zh 时优先用它）。
const elliottDegreeNames: Record<string, string> = {
  'Grand Supercycle': '大超级循环级', Supercycle: '超级循环级', Cycle: '循环级',
  Primary: '基本级', Intermediate: '中型级', Minor: '小型级',
  Minute: '细级', Minuette: '微级', Subminuette: '次微级',
}
export function elliottDegreeName(name: string): string {
  return elliottDegreeNames[name] ?? name
}
export function waveDegreeName(degree: { name: string; name_zh?: string } | null | undefined): string | null {
  if (!degree) return null
  return degree.name_zh ?? elliottDegreeName(degree.name)
}

// 浪级记号模板，与后端 elliott_degree.DEGREES 的 (推动, 调整) 模板逐项镜像：
// [大超级循环 ((I))/((A))] [超级循环 (I)/(A)] [循环 I/A] [基本 [1]/[A]] [中型 (1)/(A)]
// [小型 1/A] [细 i/a] [微 (i)/(a)] [次微 [i]/[a]]。
// 图表标记不支持分级字体时，靠记号本身（括号层级、罗马数字、大小写）区分浪级。
const waveDegreeStyles: [string, string][] = [
  ['((I))', '((A))'], ['(I)', '(A)'], ['I', 'A'], ['[1]', '[A]'], ['(1)', '(A)'],
  ['1', 'A'], ['i', 'a'], ['(i)', '(a)'], ['[i]', '[a]'],
]
const waveRomanNumerals = ['I', 'II', 'III', 'IV', 'V']

/** 把后端原始浪序（1–5 / A–E）按浪级记号体系改写；0、W/X/Y 等角色记号与未知浪级原样返回。 */
export function waveDegreeLabel(index: number | null | undefined, label: string): string {
  if (index == null || index < 0 || index >= waveDegreeStyles.length) return label
  const [motive, corrective] = waveDegreeStyles[index]
  if (/^[1-5]$/.test(label)) {
    const base = motive.match(/[a-zA-Z0-9]/)?.[0]
    if (!base) return label
    const token = base === 'I' ? waveRomanNumerals[Number(label) - 1]
      : base === 'i' ? waveRomanNumerals[Number(label) - 1].toLowerCase() : label
    return motive.replace(base, token)
  }
  if (/^[A-E]$/.test(label)) {
    const base = corrective.match(/[a-zA-Z0-9]/)?.[0]
    if (!base) return label
    return corrective.replace(base, base === 'a' ? label.toLowerCase() : label)
  }
  return label
}

// 波浪主选治理状态：平票弃权（tied）与证据不足（unavailable）是两种
// 不同的无主选原因，展示时必须区分。
const elliottSelectionStatusNames: Record<string, string> = {
  primary: '治理主选已定', tied: '平票弃权', unavailable: '暂无主选',
  watch_only: '仅观察结构', no_valid_projection: '主选暂无有效预测',
}
export function elliottSelectionStatusName(status: string): string {
  return elliottSelectionStatusNames[status] ?? status
}

// 软指引评分分量名。
const guidelineComponentNames: Record<string, string> = {
  fib: '斐波那契', time: '时间比例', alternation: '交替', channel: '通道', volume: '成交量', momentum: '动量背离',
}
export function guidelineComponentName(key: string): string {
  return guidelineComponentNames[key] ?? key
}

// 软指引证据状态（量能、动量、三角量能等）。
const guidelineStatusNames: Record<string, string> = {
  pass: '通过', fail: '未通过', indeterminate: '证据不足',
}
export function guidelineStatusName(status: string): string {
  return guidelineStatusNames[status] ?? status
}

// 经典通道（Frost/Prechter）类型与端点状态。
const classicChannelKindNames: Record<string, string> = {
  initial_1_3_through_2: '1–3 过 2', revised_2_4_through_3: '2–4 过 3', revised_2_4_through_1: '2–4 过 1（备选）',
}
export function classicChannelKindName(kind: string): string {
  return classicChannelKindNames[kind] ?? kind
}
const classicChannelStatusNames: Record<string, string> = {
  touch: '触轨', no_touch: '未触轨',
  endpoint_before_channel_available: '端点早于通道可用', endpoint_not_confirmed: '端点待确认',
}
export function classicChannelStatusName(status: string): string {
  return classicChannelStatusNames[status] ?? status
}

// 冻结通道上的过冲（throw-over）事件序列状态。
const throwOverStatusNames: Record<string, string> = {
  no_touch: '未触轨', touch_only: '仅触轨',
  throw_over_open: '已越界未回归（过冲）', throw_over_returned: '过冲后已回归',
  throw_over_reentry_ambiguous: '过冲回归待核（同根 K 线）',
}
export function throwOverStatusName(status: string): string {
  return throwOverStatusNames[status] ?? status
}

// 末浪延长后的双重回撤跟踪状态（情景旁证，非判定）：五浪延长经细分
// 确认后，修正是否两次经过延长起点。
const doubleRetracementStatusNames: Record<string, string> = {
  no_pass: '尚未经过延长起点', first_pass: '已第一次经过延长起点',
  double_retracement: '双重回撤（两次经过延长起点）',
}
export function doubleRetracementStatusName(status: string): string {
  return doubleRetracementStatusNames[status] ?? status
}

// 层级浪位路径（如 III-[3]）的依据：跨周期对账的精确子浪覆盖，或联立
// 分析的父腿语境定位。两者强度不同，展示时必须区分。
const wavePathBasisNames: Record<string, string> = {
  reconciled: '对账确认', parent_context: '父腿语境',
}
export function wavePathBasisName(basis: string): string {
  return wavePathBasisNames[basis] ?? basis
}

// 连接浪（X 浪）细分证明状态。
const connectorProofStatusNames: Record<string, string> = {
  unverified: '细分待证', geometry_only: '仅几何吻合', recursive_pass: '递归语法通过', budget_exhausted: '预算耗尽，待证',
}
export function connectorProofStatusName(status: string): string {
  return connectorProofStatusNames[status] ?? status
}

// 第三浪延长确认后的第五浪目标关系。
const extensionRelationNames: Record<string, string> = {
  wave5_equality_with_wave1: '第 5 浪与第 1 浪等长', wave5_0_618_of_wave1: '第 5 浪为第 1 浪的 0.618',
}
export function extensionRelationName(relation: string): string {
  return extensionRelationNames[relation] ?? relation
}

// 跨周期复核状态与原因。
const crossPeriodStatusNames: Record<string, string> = {
  exact_direct_children: '直接子浪语法及日线端点吻合',
  exact_endpoints_leaf_geometry: '日线端点与子浪几何吻合，更细结构待证',
  partial_direct_children: '部分子浪已有证据，整组待确认',
  budget_exhausted: '搜索预算耗尽，证据待补',
  child_combination_budget_exhausted: '子浪配型搜索预算耗尽',
  unresolved: '直接子浪证据待确认',
}
export function crossPeriodStatusName(status: string): string {
  return crossPeriodStatusNames[status] ?? status
}
const crossPeriodReasonNames: Record<string, string> = {
  source_extreme_missing_ambiguous_or_out_of_order: '粗周期极值缺失、重复或日线先后有歧义',
  endpoint_not_confirmed_on_fine_axis: '端点尚无独立日线分型证据',
  anchored_extreme_overrun: '细级极值越过了父浪锚点',
  insufficient_fine_pivots: '区间内日线拐点不足',
  no_complete_direct_child_proof: '缺少符合父浪语法的完整子浪组',
  bounded_search: '搜索已达边界',
  pivot_limit: '锚定区间的拐点超过搜索上限',
  endpoint_query_limit: '独立端点证明触及上限',
  shared_budget_exhausted: '候选共用的搜索预算已用完',
  incompatible_child_families: '各段各有候选，子浪类型无法组成合法整组',
  source_endpoints_out_of_order: '映射后的端点在同一周期或先后不明',
  missing_extreme: '较细周期缺少该价格的源极值',
  ambiguous_extreme: '多根日线给出同一极值',
  ambiguous_weekly_extreme: '同一周内多根日线给出相同极值',
  weekly_history_unavailable: '端点所在周线未收盘或没有可核对的周线',
  weekly_extreme_mismatch: '月线端点与该周真实极值不一致',
  parent_grammar_unavailable: '当前父浪缺少适用的子浪语法',
  shared_daily_endpoints_and_parent_grammar: '日线端点与整组父子浪语法已核对',
  direct_children_match_parent_but_finer_subdivision_unproved: '子浪几何吻合，更细部分未取得证明',
  adaptive_scale_geometry: '固定端点的多尺度几何候选，细浪待证',
  adaptive_scale_children_require_finer_proof: '多尺度子浪满足全行情价格规则，完整细浪树待证',
}
export function crossPeriodReasonName(reason: string): string | undefined {
  return crossPeriodReasonNames[reason]
}
const adjacentStatusNames: Record<string, string> = {
  exact_month_week_day: '月、周、日逐层吻合',
  weekly_children_daily_unproved: '周线子浪吻合，部分日线子浪待证',
  unresolved: '月线至周线的结构待证',
}
export function adjacentStatusName(status: string): string {
  return adjacentStatusNames[status] ?? status
}

// ---------- 缠论 ----------

// 买卖点：后端 type 为 1/2/3，展示用一买/二买/三买（一卖/二卖/三卖）。
const chanPointNumerals: Record<string, string> = { '1': '一', '2': '二', '3': '三' }
export function chanPointName(type: string | number, side: 'buy' | 'sell'): string {
  const numeral = chanPointNumerals[String(type)]
  const label = side === 'buy' ? '买' : '卖'
  return numeral ? `${numeral}${label}` : `${type}${label}`
}

// 点链 kind（buy1/sell3/quasi_buy3 等）与类买卖点。
const chanPointKindNames: Record<string, string> = {
  buy1: '一买', sell1: '一卖', buy2: '二买', sell2: '二卖', buy3: '三买', sell3: '三卖',
  quasi_buy3: '类三买', quasi_sell3: '类三卖',
}
export function chanPointKindName(kind: string): string {
  return chanPointKindNames[kind] ?? kind
}

// 背驰主判定与佐证口径：主判定为 F1 分区 MACD 面积口径，其余三套只作佐证。
const chanDivergenceVerdictNames: Record<string, string> = {
  divergence: '背驰', no_divergence: '无背驰', insufficient_evidence: '证据不足',
}
export function chanDivergenceVerdictName(verdict: string): string {
  return chanDivergenceVerdictNames[verdict] ?? verdict
}
const chanDivergenceCalibreNames: Record<string, string> = {
  f1_partition_macd_area: 'F1 分区 MACD 面积', macd_area: 'MACD 面积',
  ma_area: '均线面积', unit_travel_proxy: '单元行程代理',
}
export function chanDivergenceCalibreName(calibre: string): string {
  return chanDivergenceCalibreNames[calibre] ?? calibre
}

// 级别代码 L1/L2… 展示为第 N 级。
export function chanLevelName(level: string | number): string {
  if (typeof level === 'number') return `第 ${level} 级`
  const match = /^L(\d+)$/.exec(level)
  return match ? `第 ${match[1]} 级` : level
}

// F1 完整走势状态与回放起点口径。
const chanF1StatusNames: Record<string, string> = {
  conditional_on_window_origin: '按行情窗口起点条件确认',
  insufficient_complete_structure: '当前完整走势证据不足',
  confirmed_segment_revision: '线段证据修订待核',
  completed_movement_revision: '走势证据修订待核',
  segment_discontinuity: '走势连续性待核',
}
export function chanF1StatusName(status: string): string {
  return chanF1StatusNames[status] ?? status
}
const chanF1OriginLimitNames: Record<string, string> = {
  lookback_limit: '触及历史回放上限',
  missing_session: '从最近一次缺档之后回放',
  archive_start: '从可用行情起点回放',
  minute_session: '以经日线核验的完整分钟会话为起点',
}
export function chanF1OriginLimitName(limit: string): string {
  return chanF1OriginLimitNames[limit] ?? '行情起点待核'
}

// 区间套嵌套级别状态。
const chanNestedStatusNames: Record<string, string> = {
  bc: '背驰', candidate: '候选', confirmed: '已确认', rejected: '规则否决',
  insufficient_evidence: '证据不足', force_missing: '未比较力度',
  force_unavailable: '力度数据不足', not_covered: '覆盖不足', no_new_extreme: '未创新极值',
}
export function chanNestedStatusName(status: string): string {
  return chanNestedStatusNames[status] ?? status
}

// 两重表里关系的病情阶段（第 91 课口径）。
const chanDiseaseStageNames: Record<string, string> = {
  healthy: '未病', warning: '未病预警', prodromal: '欲病', critical: '关键位',
  onset: '向已病发展', sick_worst: '已病（最重）', sick_second: '已病（第二档）',
  sick_third: '已病（第三档）', turn_window: '转机窗口', recovering: '修复中',
}
export function chanDiseaseStageName(stage: string): string {
  return chanDiseaseStageNames[stage] ?? stage
}

// 中枢演化类型。
const chanCenterKindNames: Record<string, string> = {
  formed: '中枢形成', extended: '中枢延伸', expanded_up: '波动重叠构造上级中枢', reorganized: '九段重组构造上级中枢',
}
export function chanCenterKindName(kind: string): string {
  return chanCenterKindNames[kind] ?? kind
}

// 原著辅助规则：均线点、均线预警、缺口、分型力度、均线突破、布林状态、分型区间阶段、中枢震荡强弱。
const chanMaPointKindNames: Record<string, string> = {
  ma_buy1_candidate: '均线辅助一买候选', ma_sell1_candidate: '均线辅助一卖候选',
  ma_buy2_candidate: '均线辅助二买候选', ma_sell2_candidate: '均线辅助二卖候选',
}
export function chanMaPointKindName(kind: string): string {
  return chanMaPointKindNames[kind] ?? kind
}
const chanMaWarningStatusNames: Record<string, string> = {
  warning: '满足预警条件', no_warning: '当前不满足', insufficient_evidence: '证据不足',
}
export function chanMaWarningStatusName(status: string): string {
  return chanMaWarningStatusNames[status] ?? status
}
const chanGapStatusNames: Record<string, string> = {
  unfilled: '未回补', filled_new_extreme: '回补后创新极值', filled_no_new_extreme: '回补后暂未创新极值',
}
export function chanGapStatusName(status: string): string {
  return chanGapStatusNames[status] ?? status
}
const chanFxPowerNames: Record<string, string> = {
  weak: '弱', neutral: '一般', strong: '强', severe: '极弱',
}
export function chanFxPowerName(power: string): string {
  return chanFxPowerNames[power] ?? power
}
const chanMaBreakNames: Record<string, string> = {
  effective: '已确认破位', testing: '越线未确认', none: '未越线',
}
export function chanMaBreakName(state: string): string {
  return chanMaBreakNames[state] ?? state
}
const chanBollStateNames: Record<string, string> = {
  super_up: '超强（上轨之上）', super_down: '超强（下轨之下）', normal: '常态',
}
export function chanBollStateName(state: string): string {
  return chanBollStateNames[state] ?? state
}
const chanFractalPhaseNames: Record<string, string> = {
  waiting: '等待', constructing: '构造中', testing: '测试中', completed: '已完成', failed: '已失败',
}
export function chanFractalPhaseName(phase: string): string {
  return chanFractalPhaseNames[phase] ?? phase
}
const chanOscStrengthNames: Record<string, string> = {
  strong: '偏强', weak: '偏弱', balanced: '均衡', empty: '无样本',
}
export function chanOscStrengthName(strength: string): string {
  return chanOscStrengthNames[strength] ?? strength
}

// ---------- 江恩理论 ----------

// 时间窗口轴状态（自然日/交易日/第 N 根）。
const gannWindowStatusNames: Record<string, string> = {
  cancelled: '已取消', pre_confirmation: '确认前', same_bar_order_unknown: '同根待证',
  elapsed: '已过', pending: '待到期', target_unavailable: '无日期', calendar_uncovered: '锚点日历缺失',
  beyond_calendar: '超出已公布日历',
}
export function gannWindowStatusName(status: string): string {
  return gannWindowStatusNames[status] ?? status
}

// 原版时价方正的锚点类型。
const gannSquareKindNames: Record<string, string> = {
  high: '高点', low: '低点', range: '价差',
}
export function gannSquareKindName(kind: string): string {
  return gannSquareKindNames[kind] ?? kind
}

// 日内顺序证据状态。
const gannIntradayStatusNames: Record<string, string> = {
  observed: '已观测', no_ambiguous_bars: '无顺序歧义 K 线', unsupported_asset: '该资产不支持',
  unverified_minute_basis: '分钟口径未核验', insufficient_data: '数据不足',
  price_coordinates_mismatch: '价格坐标不一致', ordered: '顺序已确定', intrabar_order_unknown: '同根顺序未定',
}
export function gannIntradayStatusName(status: string): string {
  return gannIntradayStatusNames[status] ?? status
}

// 角度线相对位置与触线事件。
const gannAnglePositionNames: Record<string, string> = {
  above: '线之上', below: '线之下', equal: '恰在线上',
}
export function gannAnglePositionName(position: string): string {
  return gannAnglePositionNames[position] ?? position
}
const gannAngleEventKindNames: Record<string, string> = {
  touch: '触线', break_up: '收盘上破', break_down: '收盘下破',
}
export function gannAngleEventKindName(kind: string): string {
  return gannAngleEventKindNames[kind] ?? kind
}

// 锚点价位事件。
const gannAnchorEventKindNames: Record<string, string> = {
  touch: '触价', gap_over: '跳空跨越', break_up: '收盘上破', break_down: '收盘下破',
  retest_held: '回试守位', retest_failed: '回试失效',
}
export function gannAnchorEventKindName(kind: string): string {
  return gannAnchorEventKindNames[kind] ?? kind
}
