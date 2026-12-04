import { describe, expect, it } from 'vitest'
import {
  chanBollStateName, chanDiseaseStageName, chanLevelName, chanMaPointKindName, chanPointKindName,
  chanPointName, coverageName, directionName, elliottDegreeName, elliottFamilyName, elliottGrammarStatusName,
  elliottSubtypeName, extensionRelationName, forecastMethodName, gannAngleEventKindName, gannAnglePositionName,
  gannIntradayStatusName, gannSquareKindName, gannWindowStatusName, periodName, priceBasisName,
  doubleRetracementStatusName, throwOverStatusName, waveDegreeLabel, waveDegreeName, wavePathBasisName,
} from './theoryLabels'

describe('theoryLabels 共享与波浪文案', () => {
  it('周期、价格口径与覆盖状态用中文展示', () => {
    expect(periodName('day')).toBe('日线')
    expect(periodName('week')).toBe('周线')
    expect(periodName('month')).toBe('月线')
    expect(priceBasisName('raw')).toBe('不复权')
    expect(priceBasisName('qfq')).toBe('前复权')
    expect(coverageName('checked')).toBe('已核验')
    expect(coverageName('truncated_at_missing_session')).toBe('缺档截断')
  })

  it('方向枚举不再直达界面', () => {
    expect(directionName('up')).toBe('上行')
    expect(directionName('down')).toBe('下行')
    expect(directionName('上行')).toBe('上行')
  })

  it('浪型家族与子型用中文浪型名，平台子型保持既有口径', () => {
    expect(elliottFamilyName('I')).toBe('推动')
    expect(elliottFamilyName('F')).toBe('平台')
    expect(elliottFamilyName('CMB')).toBe('横向组合')
    expect(elliottSubtypeName('F', 'regular')).toBe('普通')
    expect(elliottSubtypeName('F', 'unresolved')).toBe('子型待定')
    expect(elliottSubtypeName('T', 'contracting')).toBe('收敛')
    expect(elliottSubtypeName('T', 'barrier')).toBe('屏障')
    expect(elliottSubtypeName('L', 'expanding')).toBe('扩张')
    expect(elliottSubtypeName('I', 'short')).toContain('截短')
    expect(elliottSubtypeName('MZ', 'double')).toBe('双重')
  })

  it('语法状态与预测方法保持既有中文文案', () => {
    expect(elliottGrammarStatusName('review_only')).toBe('研究待核')
    expect(elliottGrammarStatusName('recursive_pass')).toBe('可观测递归语法通过')
    expect(forecastMethodName('active_3')).toBe('进行中第三浪')
    expect(forecastMethodName('active_C')).toBe('进行中C浪')
  })

  it('九级浪级用中文名，后端 name_zh 优先', () => {
    expect(elliottDegreeName('Primary')).toBe('基本级')
    expect(elliottDegreeName('Grand Supercycle')).toBe('大超级循环级')
    expect(elliottDegreeName('Subminuette')).toBe('次微级')
    expect(waveDegreeName({ name: 'Primary', name_zh: '基本级' })).toBe('基本级')
    expect(waveDegreeName({ name: 'Minor' })).toBe('小型级')
    expect(waveDegreeName(null)).toBeNull()
  })

  it('过冲与延长目标关系用中文展示', () => {
    expect(throwOverStatusName('throw_over_returned')).toBe('过冲后已回归')
    expect(throwOverStatusName('throw_over_open')).toContain('过冲')
    expect(extensionRelationName('wave5_equality_with_wave1')).toBe('第 5 浪与第 1 浪等长')
    expect(extensionRelationName('wave5_0.618_of_wave1')).toContain('0.618')
  })

  it('双重回撤跟踪状态用中文展示，未知值原样回退', () => {
    expect(doubleRetracementStatusName('double_retracement')).toBe('双重回撤（两次经过延长起点）')
    expect(doubleRetracementStatusName('first_pass')).toBe('已第一次经过延长起点')
    expect(doubleRetracementStatusName('no_pass')).toBe('尚未经过延长起点')
    expect(doubleRetracementStatusName('unknown_status')).toBe('unknown_status')
  })

  it('浪位路径依据区分对账确认与父腿语境', () => {
    expect(wavePathBasisName('reconciled')).toBe('对账确认')
    expect(wavePathBasisName('parent_context')).toBe('父腿语境')
    expect(wavePathBasisName('unknown_basis')).toBe('unknown_basis')
  })
})

describe('theoryLabels 缠论文案', () => {
  it('买卖点用一买/二买/三买与一卖/二卖/三卖展示', () => {
    expect(chanPointName(1, 'buy')).toBe('一买')
    expect(chanPointName(2, 'buy')).toBe('二买')
    expect(chanPointName('3', 'sell')).toBe('三卖')
    expect(chanPointKindName('buy3')).toBe('三买')
    expect(chanPointKindName('quasi_buy3')).toBe('类三买')
    expect(chanPointKindName('quasi_sell3')).toBe('类三卖')
  })

  it('级别代码 L1/L2 展示为第 N 级', () => {
    expect(chanLevelName('L1')).toBe('第 1 级')
    expect(chanLevelName('L3')).toBe('第 3 级')
    expect(chanLevelName(2)).toBe('第 2 级')
  })

  it('表里病情阶段与辅助状态用中文展示', () => {
    expect(chanDiseaseStageName('healthy')).toBe('未病')
    expect(chanDiseaseStageName('prodromal')).toBe('欲病')
    expect(chanDiseaseStageName('turn_window')).toBe('转机窗口')
    expect(chanBollStateName('super_up')).toContain('超强')
    expect(chanMaPointKindName('ma_buy1_candidate')).toBe('均线辅助一买候选')
  })
})

describe('theoryLabels 江恩文案', () => {
  it('时间窗口与方正锚点用中文展示', () => {
    expect(gannWindowStatusName('pending')).toBe('待到期')
    expect(gannWindowStatusName('same_bar_order_unknown')).toBe('同根待证')
    expect(gannSquareKindName('high')).toBe('高点')
    expect(gannSquareKindName('range')).toBe('价差')
  })

  it('日内顺序证据与角度线位置/事件用中文展示', () => {
    expect(gannIntradayStatusName('ordered')).toBe('顺序已确定')
    expect(gannIntradayStatusName('intrabar_order_unknown')).toBe('同根顺序未定')
    expect(gannAnglePositionName('above')).toBe('线之上')
    expect(gannAngleEventKindName('break_down')).toBe('收盘下破')
  })
})

describe('theoryLabels 浪级记号', () => {
  it('按后端 DEGREES 模板改写浪序记号，括号与罗马数字即浪级', () => {
    expect(waveDegreeLabel(0, '3')).toBe('((III))')
    expect(waveDegreeLabel(1, '3')).toBe('(III)')
    expect(waveDegreeLabel(2, '3')).toBe('III')
    expect(waveDegreeLabel(3, '3')).toBe('[3]')
    expect(waveDegreeLabel(4, '3')).toBe('(3)')
    expect(waveDegreeLabel(5, '3')).toBe('3')
    expect(waveDegreeLabel(6, '3')).toBe('iii')
    expect(waveDegreeLabel(7, '3')).toBe('(iii)')
    expect(waveDegreeLabel(8, '3')).toBe('[iii]')
    expect(waveDegreeLabel(3, 'B')).toBe('[B]')
    expect(waveDegreeLabel(6, 'B')).toBe('b')
    expect(waveDegreeLabel(2, 'B')).toBe('B')
  })

  it('原点、组合浪角色与未知浪级原样返回', () => {
    expect(waveDegreeLabel(3, '0')).toBe('0')
    expect(waveDegreeLabel(3, 'W')).toBe('W')
    expect(waveDegreeLabel(3, 'X')).toBe('X')
    expect(waveDegreeLabel(null, '3')).toBe('3')
    expect(waveDegreeLabel(99, '3')).toBe('3')
  })
})
