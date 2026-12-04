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
