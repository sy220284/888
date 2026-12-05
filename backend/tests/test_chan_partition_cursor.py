"""Independent pre-refactor partition oracle and incremental parity."""
from datetime import datetime,timedelta
from random import Random
from types import SimpleNamespace
from typing import List, Optional
import json

from chan.recurse import CausalPartitionCursor, _level_up_traced, _unit_dir
from chan._intervals import _find_center, _overlap3, _overlap_center, _range3
from chan.decompose import MoveType, _build

def _reference_partition(units, *, start=0, completed_at=None):
    """同一f2计算附中枢形成/延伸索引, start须是已确认切分边界。"""
    # VENDORED-LOCAL-CHANGE: keep global unit indices when resuming a suffix.
    if not 0 <= start <= len(units):
        raise ValueError("invalid confirmed partition boundary")
    n = len(units)
    out: List[MoveType] = []
    traces = []
    spans = []

    def emit(move, evidence=None):
        out.append(move)
        traces.append(tuple(spans))
        if completed_at is not None:
            completed_at.append(evidence)

    if n == 0:
        return out, traces
    pos = start
    while pos < n:
        # --- 阶段 A: 定位高一级别中枢(最早三单元重叠组), 前为进入段 a ---
        spans = []
        j = _find_center(units, pos)
        if j is None:
            # 剩余单元不成中枢: 残段, 不构成走势类型
            emit(_build(units, pos, n - 1, [], None,
                              "incomplete", False))
            break
        # 进入段 a = units[pos..j-1](课 39 a+A 模型, a 可为空/多单元)
        entry_dir = _unit_dir(units[pos]) if j > pos else None
        centers = [_range3(units, j)]
        spans = [(j, j+2, j+2)]
        kind = "consolidation"
        k = j + 3      # 中枢后逐单元扫描位置
        leave_start: Optional[int] = None   # 离开单元索引(待确认)
        while True:
            if k >= n:
                # 单元耗尽: 含中枢但离开后走势未确认结束
                emit(_build(units, pos, n - 1, centers,
                                  entry_dir, kind, False))
                pos = n
                break
            unit = units[k]
            center = centers[-1]
            if _overlap_center(unit, center):
                if leave_start is None:
                    # 与最后中枢区间重叠且未离开过: 中枢延伸
                    # (课 17/20, 与同级别分解课 38"重叠即切分"的
                    # 最大差异)——归并进当前走势类型继续生长
                    a, b, _ = spans[-1]
                    spans[-1] = (a, b, k)
                    k += 1
                    continue
                # 离开后回抽进中枢区间: 课 39 A3 跌回 a 高点,
                # A1A2A3 构成高一级别中枢情形——当前走势类型完成于
                # 前一单元(含离开单元), 回抽单元开启下一走势类型
                emit(_build(units, pos, k - 1, centers,
                                  entry_dir, kind, True), k)
                pos = k
                break
            # unit 与最后中枢区间完全不重叠: 离开单元(track_zs 同口径)
            if leave_start is None:
                leave_start = k
            elif k - 2 >= leave_start and _overlap3(units, k - 2):
                # 离开单元起的三单元重叠组恰于本单元完成(离开单元
                # 参与新中枢构造, 与 track_zs "离开段参与下一中枢"
                # 同口径)
                z2 = _range3(units, k - 2)
                if z2[0] > center[1]:
                    new_dir = "up"    # 新中枢整体在前中枢之上: 上涨延续
                elif z2[1] < center[0]:
                    new_dir = "down"  # 新中枢整体在前中枢之下: 下跌延续
                else:
                    # 第二中枢与前中枢区间部分重叠(理论不可达, 规则 5
                    # 防御分支): 按反向处理, 完成于离开单元前
                    new_dir = None
                if new_dir is None or \
                        (entry_dir is not None and entry_dir != new_dir):
                    # 方向相反: 当前走势类型完成于离开单元前,
                    # 离开单元归下一走势类型(作为其进入段 a 的一部分)
                    emit(_build(units, pos, leave_start - 1, centers,
                                      entry_dir, kind, True), k)
                    pos = leave_start
                    break
                # 同向延续要求进入方向一致; a 为空时由中枢移动方向补定
                if entry_dir is None:
                    entry_dir = new_dir
                # 趋势延续: 吸收第二中枢, 继续生长(课 35: 依次保持
                # 第 N 个中枢比第 N-1 个高的状态 = 上涨延续)
                kind = new_dir
                centers.append(z2)
                spans.append((k-2, k, k))
                leave_start = None
            k += 1
    return out, traces


def test_partition_cursor_matches_previous_algorithm_every_prefix_and_restore():
    rng=Random(261204)
    for sample in range(30):
        units=[]
        for i in range(100):
            p=rng.uniform(20,100)
            q=rng.uniform(20,100)
            start=datetime(2025,1,1)+timedelta(days=i)
            units.append(SimpleNamespace(direction="up" if i%2 else "down",
                                         low=min(p,q), high=max(p,q),start_dt=start,end_dt=start+timedelta(days=1)))
        cursor=CausalPartitionCursor()
        moves,traces,confirmations=[],[],[]
        for stop in range(1,len(units)+1):
            for move,spans,at in cursor.advance(units,stop):
                moves.append(move.to_dict());traces.append(spans);confirmations.append(at)
            if stop%11==0:
                cursor=CausalPartitionCursor(state=json.loads(json.dumps(cursor.checkpoint())))
            tail=cursor.tail(units)
            expected_at=[]
            expected_moves,expected_traces=_reference_partition(units[:stop],completed_at=expected_at)
            actual_moves=moves+([tail.to_dict()] if tail else [])
            actual_traces=traces+([tuple(cursor.spans)] if tail else [])
            assert actual_moves==[move.to_dict() for move in expected_moves]
            assert actual_traces==expected_traces
            assert confirmations+([None] if tail else [])==expected_at
        current, current_traces=_level_up_traced(units)
        expected,expected_traces=_reference_partition(units)
        assert [m.to_dict() for m in current]==[m.to_dict() for m in expected]
        assert current_traces==expected_traces
