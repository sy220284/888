# -*- coding: utf-8 -*-
"""完成走势类型的递归确认(课35/84/102, 工程证据时间契约)。

课35: “三个连续的最低级别走势类型之间, 如果发生重叠关系”形成
高一级别中枢。课84: “级别, 本质上与时间无关”; f1和f2可不同。
因此输入须是调用方已确认的最低层走势类型, 或本入口的上层结果,
不是单笔/线段或全样本MoveType.complete。本模块沿用level_up的
允许延伸f2切分, 不采用课38不延伸的同级切分, 不新增背驰完成规则。

按证据到达位置一次扫描可见前缀, 首次complete才冻结结果。完成所用
证据可能在走势端点之后、甚至属于下一走势; confirmed_dt不能只
取组成单元的最晚确认时间。输入身份、价格坐标与完成版本须冻结,
本入口不证明提供者的基础走势识别正确或自动建立一类点/因果中枢。
"""
from collections import namedtuple
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json

from chan.bars import _bar_time
from chan.recurse import CausalPartitionCursor, _level_up_traced
from functools import lru_cache
from chan.second import ConfirmedMove, _price, _text, _time


class ConfirmedMoveType(namedtuple('ConfirmedMoveTypeBase',
                                  'move_id level kind direction start_dt end_dt '
                                  'start_price end_price low high confirmed_dt '
                                  'unit_ids evidence_ids centers')):
    """已确认f2走势的不可变快照, 数值单位沿用输入价格坐标。

    direction保留原f2进入方向, 可为None, 不等于端点净涨跌方向。
    unit_ids为覆盖的次级单元; evidence_ids为首次完成时的全部可见
    次级前缀(保守完整证据), 含可能处于端点之后的确认单元。
    centers为冻结的(zd,zg)元组, 触沿交集可退化为一个价格。
    调用方也可按声明的f1规则冻结最低层完整类型, 须有真实完成时间
    及全部字段; 不能仅改名包装单笔/线段。move_id只在同一标的、
    输入版本及级别链内稳定, 不是全局身份。
    """
    __slots__ = ()

    @property
    def complete(self):
        return True

    def to_dict(self):
        out = dict(self._asdict())
        for key in ('start_dt', 'end_dt', 'confirmed_dt'):
            out[key] = str(out[key])
        for key in ('unit_ids', 'evidence_ids', 'centers'):
            out[key] = [list(v) if isinstance(v, tuple) else v for v in out[key]]
        out['complete'] = True
        return out

    def to_confirmed_move(self):
        """转二/三类点输入, 以端点净涨跌表示整体回抽/回试方向。

        保留身份、全程极值及实际确认时间; 不生成点位上下文、中枢
        或背驰证据。平端点的盘整无法用up/down表达, 显式报错,
        调用方不能丢弃该段后拼接两侧走势。原进入方向仍在本对象。
        """
        start, end = _price(self.start_price), _price(self.end_price)
        if start == end:
            raise ValueError('平端点走势不能转换为有向ConfirmedMove')
        return ConfirmedMove(self.move_id, self.level, 'up' if end > start else 'down',
                             self.start_dt, self.end_dt, start, end, self.low,
                             self.high, self.confirmed_dt)


def _visible_units(units, as_of, next_level):
    if not isinstance(units, (list, tuple)):
        raise TypeError('units须为list或tuple')
    _text(next_level)
    cutoff, time_kind = _bar_time(as_of)
    visible, future, ids, level = [], False, set(), None
    for unit in units:
        if not isinstance(unit, (ConfirmedMove, ConfirmedMoveType)):
            raise ValueError('只接受已确认走势类型, 不接受笔/线段或裸MoveType')
        known = _time(unit.confirmed_dt, time_kind)
        if known > cutoff:
            future = True
            continue  # 未来身份、价格、级别和区间不读取。
        if future:
            raise ValueError('可见单元须为连续前缀, 乱序到达须由调用方重建版本')
        _text(unit.move_id)
        _text(unit.level)
        if unit.move_id in ids:
            raise ValueError('可见单元身份须唯一')
        ids.add(unit.move_id)
        if level is None:
            level = unit.level
        if unit.level != level or next_level == level:
            raise ValueError('输入须同级, next_level须为不同的递归相邻级别名')
        start, end = _time(unit.start_dt, time_kind), _time(unit.end_dt, time_kind)
        if not start < end <= known:
            raise ValueError('须start_dt<end_dt<=confirmed_dt')
        low, high = _price(unit.low), _price(unit.high)
        s, e = _price(unit.start_price), _price(unit.end_price)
        if not low <= min(s, e) <= max(s, e) <= high:
            raise ValueError('端点价格须在全程极值内')
        if isinstance(unit, ConfirmedMove):
            if (unit.direction not in ('up', 'down') or
                    (unit.direction == 'up' and e <= s) or
                    (unit.direction == 'down' and e >= s)):
                raise ValueError('基础走势方向须与端点价格一致')
        else:
            _validate_type(unit)
        if visible:
            previous = visible[-1]
            if (previous.end_dt != unit.start_dt or previous.end_price != s):
                raise ValueError('次级走势时间与端点价格须连续, 不能跳段')
            if _time(previous.confirmed_dt, time_kind) > known:
                raise ValueError('确认时间须随走势顺序非递减')
        visible.append(unit)
    return visible, time_kind


def _validate_type(unit):
    """检查冻结f2快照的形状, 不将结构校验当作理论原图证明。"""
    if unit.kind not in ('up', 'down', 'consolidation') or unit.direction not in (None, 'up', 'down'):
        raise ValueError('无中枢残段不是完成走势类型')
    if not isinstance(unit.centers, tuple) or not unit.centers:
        raise ValueError('完成走势须有冻结中枢元组')
    previous = None
    for center in unit.centers:
        if not isinstance(center, tuple) or len(center) != 2:
            raise ValueError('中枢须为(zd,zg)元组')
        zd, zg = [_price(v) for v in center]
        if not unit.low <= zd <= zg <= unit.high:
            raise ValueError('中枢区间须在走势全程极值内')
        if previous is not None and (unit.kind == 'consolidation' or
                (unit.kind == 'up' and zd <= previous[1]) or
                (unit.kind == 'down' and zg >= previous[0])):
            raise ValueError('趋势中枢须严格同向移动, 盘整只有一个中枢')
        previous = center
    if unit.kind in ('up', 'down') and (len(unit.centers) < 2 or unit.direction != unit.kind):
        raise ValueError('趋势须至少两个同向中枢')
    for names in (unit.unit_ids, unit.evidence_ids):
        if not isinstance(names, tuple) or not names:
            raise ValueError('组成及证据身份须为非空冻结元组')
        for name in names:
            _text(name)
        if len(set(names)) != len(names):
            raise ValueError('组成及证据身份不能重复')
    if not set(unit.unit_ids).issubset(unit.evidence_ids):
        raise ValueError('组成单元须包含在确认证据中')


_FrozenPartition = namedtuple("_FrozenPartition", "kind complete direction start_dt end_dt high low seg_start seg_end centers")


@lru_cache(maxsize=256)
def _causal_partition(prefix):
    """One immutable partition and its actual completion evidence positions."""
    completed_at = []
    moves, traces = _level_up_traced(prefix, completed_at=completed_at)
    return (tuple(_FrozenPartition(m.kind, m.complete, m.direction, m.start_dt, m.end_dt,
                                  m.high, m.low, m.seg_start, m.seg_end, tuple(m.centers))
                  for m in moves),
            tuple(tuple(tuple(span) for span in trace) for trace in traces),
            tuple(completed_at))



def unit_prefix_digest(units):
    """Identity includes the entire frozen evidence, not just movement IDs."""
    return sha256(json.dumps([u._asdict() for u in units],default=str,sort_keys=True,
                             ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()).hexdigest()


def verified_unit_prefix(units, checkpoint):
    count=checkpoint.get("count",0)
    return (0<count<=len(units) and checkpoint.get("prefix")==unit_prefix_digest(units[:count]))


def _freeze_partition(move):
    return _FrozenPartition(move.kind,move.complete,move.direction,move.start_dt,move.end_dt,
                            move.high,move.low,move.seg_start,move.seg_end,tuple(move.centers))


def advance_partition(visible, checkpoint):
    """Persist only causal completed proof coordinates and the open cursor.

    An invalidated prefix rebuilds under the same rule; an append advances
    only the still-open interval. Arrival batches are applied by the consumer.
    """
    if verified_unit_prefix(visible,checkpoint):
        cursor=CausalPartitionCursor(state=checkpoint["cursor"])
        records=list(checkpoint["completed"])
    else:
        cursor=CausalPartitionCursor()
        records=[]
    for move,spans,at in cursor.advance(visible):
        records.append({"kind":move.kind,"direction":move.direction,
                        "start":move.seg_start,"end":move.seg_end,"high":move.high,"low":move.low,
                        "centers":[list(z) for z in move.centers],
                        "spans":[list(span) for span in spans],"at":at})
    moves=[];traces=[];evidence=[]
    for row in records:
        a,b=row["start"],row["end"]
        moves.append(_FrozenPartition(row["kind"],True,row["direction"],visible[a].start_dt,
                                      visible[b].end_dt,row["high"],row["low"],a,b,
                                      tuple(tuple(z) for z in row["centers"])))
        traces.append(tuple(tuple(span) for span in row["spans"]))
        evidence.append(row["at"])
    tail=cursor.tail(visible)
    if tail is not None:
        moves.append(_freeze_partition(tail));traces.append(tuple(cursor.spans));evidence.append(None)
    checkpoint.clear()
    checkpoint.update(count=len(visible),prefix=unit_prefix_digest(visible),
                      cursor=cursor.checkpoint(),completed=records)
    return tuple(moves),tuple(traces),tuple(evidence)


_PREPARED_PARTITION=ContextVar("chan_prepared_partition",default=None)


@contextmanager
def prepared_causal_partition(units, as_of, next_level, checkpoint):
    """Scope one persisted full-prefix proof to all consumers of this level."""
    if checkpoint is None:
        yield
        return
    visible,_=_visible_units(units,as_of,next_level)
    proof=advance_partition(visible,checkpoint)
    token=_PREPARED_PARTITION.set((tuple(visible),proof))
    try:
        yield
    finally:
        _PREPARED_PARTITION.reset(token)


def _partition_for(prefix):
    prepared=_PREPARED_PARTITION.get()
    if prepared is not None and prepared[0]==prefix:
        return prepared[1]
    return _causal_partition(prefix)


def confirmed_partition(prefix):
    """Share the same causal decomposition across structure consumers."""
    moves, traces, _ = _partition_for(tuple(prefix))
    return moves, traces


# VENDORED-LOCAL-CHANGE: retain exact center formation units with a completed movement.
def confirm_level_up(units, as_of, next_level, *, center_formations=None):
    """已确认次级类型按实际到达前缀升一级, 返回ConfirmedMoveType列表。

    units: 同标的/价格坐标、同级、时间及端点价格连续的已完成单元,
      ConfirmedMove或ConfirmedMoveType; 后者保留完整类型/进入方向,
      可由声明的f1规则冻结或由本入口产生。confirmed_dt按序非递减。基础
      走势真实性由调用方声明, 不允许裸MoveType或单笔/线段替代。
    as_of: 截止时刻, 同输入时间表示/格式/UTC偏移; 未来价格不读取。
    next_level: 非空且不同于输入的递归相邻级别名, 不猜K线周期。
      同一时刻多单元整批进入, 不虚构批内不同到达时间。

    沿用level_up允许延伸的切分, 只输出complete类型, 尾部与无中枢
    残段不升为确认结果。单次因果分区记录每个完成项的证据单元位置。
    初次确认时间取证据所属的整批到达时刻, 即使晚于所有组成单元。
    不再逐前缀重复分区; 完整证据身份列表的输出成本仍随可见前缀增长。
    输入修订后重新构造可见证据, 不混淆身份。
    center_formations 可接收每个完成项各中枢的首三单元身份, 顺序和 centers 一致。
    """
    visible, time_kind = _visible_units(units, as_of, next_level)
    records = {}
    formations = {}
    # VENDORED-LOCAL-CHANGE: the causal partition already visits evidence
    # in observation order. Record completion at the exact decision index
    # and expand to its arrival batch, preserving the former prefix contract.
    moves, traces, completed_at = _partition_for(tuple(visible))
    arrival_stops = [len(visible)] * len(visible)
    stop = len(visible)
    for i in range(len(visible)-1, -1, -1):
        if i+1 < len(visible) and visible[i].confirmed_dt != visible[i+1].confirmed_dt:
            stop = i+1
        arrival_stops[i] = stop
    for move, spans, evidence in zip(moves, traces, completed_at, strict=True):
        if not move.complete:
            continue
        if evidence is None or not move.seg_end < evidence < len(visible):
            raise ValueError('完成项缺少有效的后续证据位置')
        stop = arrival_stops[evidence]
        first, last = visible[move.seg_start], visible[move.seg_end]
        identity = json.dumps([next_level, first.move_id], ensure_ascii=False, separators=(',', ':'))
        unit_ids = tuple(u.move_id for u in visible[move.seg_start:move.seg_end+1])
        records[identity] = ConfirmedMoveType(
            identity, next_level, move.kind, move.direction, move.start_dt, move.end_dt,
            first.start_price, last.end_price, move.low, move.high, visible[stop-1].confirmed_dt,
            unit_ids, tuple(u.move_id for u in visible[:stop]), tuple(move.centers))
        if center_formations is not None:
            formations[identity] = tuple(tuple(u.move_id for u in visible[start:formed+1])
                                         for start, formed, _ in spans)
    if center_formations is not None:
        center_formations.update(formations)
    return sorted(records.values(), key=lambda item: _time(item.start_dt, time_kind))
