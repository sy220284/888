# -*- coding: utf-8 -*-
"""
chan.recurse —— 级别递归 f2(课 35/63/84/102)

理论依据: 《教你炒股票 35: 给基础差的同学补补课》递归定义:
  "三个连续的最低级别走势类型之间, 如果发生重叠关系, 也就是三个
   最低级别走势类型所分别经过的价格区间有交集, 那么就形成了高一级
   别的缠中说禅中枢。有了该中枢定义, 依照在最低级别上的分类方法,
   同样在高级别上可以把走势进行完全的分类, 而这个过程可以逐级
   上推"——中枢与走势类型的循环定义由级别解开(课 35 开篇)。
  "依次保持着第 N 个中枢比 N-1 个高的状态, 那么就是上涨走势类型
   的延续; ......第 N 个中枢不再高于、即等于或低于第 N-1 个的状态,
   才可说这最低级别的上涨结束。"

《教你炒股票 84》递归函数两段式:
  "一般的递归定义, 由两部分组成, 一、f1(a0)=a1; 二、f2(an)=an+1;
   ......可以用分型、线段这样的函数关系去构造最低级别的中枢、走势
   类型, 也就是一中的 a1, 而在二中, 也就是最低级别以上, 可以用
   另一套规则去定义"——f1须明示最低层完整类型的构造, 分型/笔/线段
   可作为配件, 不直接等于完整a1; 本模块提供f2的区间聚合规则。

《教你炒股票 102》记数法:
  "任何走势, 都可以唯一地表示为 a1A1+a5A5+a30A30 的形式"——
  level_up 可逐级复合做区间聚合。解释为理论级别前须逐层证明输入
  类型完整; 嵌套次数和K线周期不提供该证明。实际确认递归由
  completion.confirm_level_up消费已确认类型并保留证据时刻。

与 chan.decompose.same_level_decompose 的关系(重要):
  两者是同一自同构状态机的两种切分语义, 输入单元都只需具备
  direction/start_dt/end_dt/high/low(XD 段或 MoveType 均可):
  - same_level_decompose(课 38/39): 该级别不定义中枢延伸——单元与
    中枢区间重叠即切分完成(延伸 6 段 = 两个盘整的连接);
  - level_up(课 17/20/35 标准递归): 允许中枢延伸——单元与中枢区间
    重叠归并进当前走势类型继续生长, 仅"离开后回抽进中枢区间"
    (课 39 A3 跌回, 构成高一级别中枢情形)或第二中枢与进入方向
    相反时才完成切分。

递归规则(逐单元状态机, 唯一, 无未来函数):
  1. 高一级别中枢 = 三个连续次级别走势类型价格区间有交集
     (课 35): 区间交集 [max(低点), min(高点)] 非空; 中枢前的单元
     全部归入进入段 a(课 39 a+A 模型同款, a 可为空/多单元)。
  2. 中枢后的单元逐个检查: 与最后中枢区间 [ZD, ZG] 重叠(端点触及
     也算) = 中枢延伸(课 17/20), 归并进当前走势类型继续; 完全
     不重叠 = 离开单元(与 track_zs 中枢完成判定同口径)。
  3. 离开后回抽进中枢区间 = 课 39"A3 跌回 a 高点, A1A2A3 构成高
     一级别中枢"情形: 当前走势类型完成于回抽单元前一个单元
     (含离开单元), 回抽单元开启下一走势类型。
  4. 离开单元起的三单元重叠组构成第二中枢(离开单元参与下一中枢
     构造, 与 track_zs 口径一致), 按其区间相对前中枢的整体位置
     判定(核心ZD/ZG严格不等式): 上移 = 工程上涨延续 /
     下移 = 工程下跌延续, 与进入方向同向则吸收进当前走势类型(课 35
     N 个中枢依次保持高低状态的延续), 方向相反则当前走势类型
     完成于离开单元前, 离开单元归下一走势类型。zs_relation另比较
     完整波动DD/GG, 本模块kind不独立证明课20严格趋势。
  5. 第二中枢与前中枢区间部分重叠的情形在逐单元扫描下不可达
     (可证: 区间重叠则其构成单元中必有一个与前中枢重叠, 逐单元
     检查先触发规则 2 延伸分支), 代码保留防御分支。
  6. 单元耗尽仍无法确认结束时 complete=False(当下视角); 剩余
     单元不足以构成中枢时标记 incomplete。

兼容: Python 3.6。
"""

from __future__ import print_function

from typing import Any, List, Optional

from chan._intervals import (_find_center, _overlap3, _overlap_center,
                             _range3)
from chan.decompose import MoveType, _build


def _unit_dir(unit: Any) -> Optional[str]:
    """进入单元的方向: XD 取 direction('up'/'down');

    MoveType 取进入方向 direction, 为 None 时退回 kind(up/down);
    盘整/残段且无进入方向时为 None。
    """
    d = getattr(unit, "direction", None)
    if d in ("up", "down"):
        return d
    k = getattr(unit, "kind", None)
    if k in ("up", "down"):
        return k
    return None


def level_up(units: List[Any]) -> List[MoveType]:
    """级别递归 f2: 次级别单元序列 -> 高一级别走势类型序列

    参数:
        units: 次级别单元序列(XD 段或 MoveType 走势类型), 每个单元
               只需具备 direction / start_dt / end_dt / high / low
               属性(方向交替非必需——盘整+盘整连接时相邻走势类型
               方向可同)。可逐级复合做区间聚合; 本入口不校验最低
               类型完整性, 也不推导实际确认时刻。严格链须显式提供
               完整F1及其确认, 再用confirm_level_up逐相邻级别递归。

    返回:
        List[MoveType], 相邻项的单元区间无缝衔接(前项 seg_end + 1 =
        后项 seg_start), 覆盖全部输入单元; 末项(或唯一项)常为
        complete=False(当下视角走势尚未确认结束)。

    唯一性: 分解每一步只用当前单元与已形成中枢, 无未来函数; 任意
        前缀的分解结果中已确认项(complete=True)在更长前缀下保持
        不变。
    """
    return _level_up_traced(units)[0]


class CausalPartitionCursor:
    """Advance the same f2 partition on an already verified append-only prefix.

    Keep only the open center/leave state; emit completed movements once.
    If a reversal cuts at the original departure, replay that still-open
    interval, never any previously completed movement.
    """
    def __init__(self, start=0, state=None):
        self.seen = start
        self._reset(start)
        if state is not None:
            self.seen = state["seen"]
            self.pos = state["pos"]
            self.cursor = state["cursor"]
            self.centers = [tuple(center) for center in state["centers"]]
            self.spans = [tuple(span) for span in state["spans"]]
            self.kind = state["kind"]
            self.entry_dir = state["entry_dir"]
            self.leave_start = state["leave_start"]
            if not 0 <= self.pos <= self.cursor <= self.seen:
                raise ValueError("invalid causal partition checkpoint")

    def _reset(self, pos):
        self.pos = self.cursor = pos
        self.centers, self.spans = [], []
        self.kind = "incomplete"
        self.entry_dir = self.leave_start = None

    def checkpoint(self):
        return {"seen":self.seen,"pos":self.pos,"cursor":self.cursor,
                "centers":list(self.centers),"spans":list(self.spans),
                "kind":self.kind,"entry_dir":self.entry_dir,"leave_start":self.leave_start}

    def advance(self, units, stop=None):
        stop = len(units) if stop is None else stop
        if not self.seen <= stop <= len(units):
            raise ValueError("partition cursor requires an append-only prefix")
        finished = []
        while self.pos < stop:
            if not self.centers:
                # Only test newly observable triples. The previous two
                # units remain available for the next confirmation.
                j = self.cursor
                while j + 2 < stop and not _overlap3(units,j):
                    j += 1
                self.cursor = j
                if j+2 >= stop:
                    break
                self.entry_dir = _unit_dir(units[self.pos]) if j > self.pos else None
                self.centers = [_range3(units,j)]
                self.spans = [(j,j+2,j+2)]
                self.kind = "consolidation"
                self.cursor = j+3
            if self.cursor >= stop:
                break
            k = self.cursor
            unit, center = units[k], self.centers[-1]
            boundary = None
            if _overlap_center(unit,center):
                if self.leave_start is None:
                    a,b,_ = self.spans[-1]
                    self.spans[-1] = (a,b,k)
                else:
                    boundary = k
            elif self.leave_start is None:
                self.leave_start = k
            elif k-2 >= self.leave_start and _overlap3(units,k-2):
                z2 = _range3(units,k-2)
                direction = "up" if z2[0]>center[1] else "down" if z2[1]<center[0] else None
                if direction is None or (self.entry_dir is not None and self.entry_dir!=direction):
                    boundary = self.leave_start
                else:
                    if self.entry_dir is None:
                        self.entry_dir = direction
                    self.kind = direction
                    self.centers.append(z2)
                    self.spans.append((k-2,k,k))
                    self.leave_start = None
            if boundary is not None:
                move = _build(units,self.pos,boundary-1,self.centers,self.entry_dir,self.kind,True)
                finished.append((move,tuple(self.spans),k))
                self._reset(boundary)
            else:
                self.cursor += 1
        self.seen = stop
        return finished

    def tail(self, units):
        if self.pos >= self.seen:
            return None
        return _build(units,self.pos,self.seen-1,self.centers,self.entry_dir,self.kind,False)


def _level_up_traced(units, *, start=0, completed_at=None):
    """Same causal f2 rule and global coordinates for batch and incremental use."""
    if not 0 <= start <= len(units):
        raise ValueError("invalid confirmed partition boundary")
    cursor = CausalPartitionCursor(start)
    completed = cursor.advance(units)
    moves = [move for move,_,_ in completed]
    traces = [spans for _,spans,_ in completed]
    if completed_at is not None:
        completed_at.extend(evidence for _,_,evidence in completed)
    tail = cursor.tail(units)
    if tail is not None:
        moves.append(tail)
        traces.append(tuple(cursor.spans))
        if completed_at is not None:
            completed_at.append(None)
    return moves,traces
