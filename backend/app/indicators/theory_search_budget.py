"""Deterministic search receipts; local proof caps do not exhaust a lane."""
from dataclasses import dataclass, field
from typing import Literal

StoppedBy = Literal["limit", "depth", "beam", "path_cap", "pivot_cap", "subquery_cap", "scale"]


@dataclass(frozen=True, slots=True)
class SearchReceipt:
    limit: int
    used: int
    stopped_by: tuple[StoppedBy, ...]
    child_limits: tuple[tuple[str, int], ...]

    @property
    def exhausted(self):
        return "limit" in self.stopped_by

    def snapshot(self):
        return {"budget": self.limit, "spent": self.used, "exhausted": self.exhausted,
                "stopped_by": list(self.stopped_by), "sub_limited": sum(n for _, n in self.child_limits),
                "child_limits": dict(self.child_limits)}


@dataclass(slots=True)
class SearchBudget:
    limit: int
    spent: int = 0
    _stops: set[StoppedBy] = field(default_factory=set)
    _children: dict[str, int] = field(default_factory=dict)

    def __post_init__(self):
        if not 0 <= self.spent <= self.limit:
            raise ValueError("搜索预算或消耗无效")

    @property
    def exhausted(self):
        return "limit" in self._stops

    @property
    def remaining(self):
        return self.limit - self.spent

    def stop(self, reason: StoppedBy):
        self._stops.add(reason)

    def charge(self, units=1):
        if units < 0:
            raise ValueError("搜索消耗不能为负")
        if units > self.remaining:
            self.stop("limit")
            return False
        self.spent += units
        return True

    def record(self, spent):
        if not self.charge(spent):
            raise ValueError("搜索引擎超出本段预算")

    def record_child(self, name, child, *, lane_bound):
        self.record(child.spent)
        for reason in child.receipt().stopped_by:
            if reason == "limit" and lane_bound:
                self.stop("limit")
            else:
                key = f"{name}:{reason}"
                self._children[key] = self._children.get(key, 0) + 1
                self.stop("subquery_cap")
        for key, count in child._children.items():
            key = f"{name}:{key}"
            self._children[key] = self._children.get(key, 0) + count
            self.stop("subquery_cap")

    def absorb(self, report):
        if report["exhausted"] != ("limit" in report["stopped_by"]):
            raise ValueError("搜索收据停止原因与耗尽标志不一致")
        self.record(report["spent"])
        self._stops.update(report["stopped_by"])
        for key, count in report["child_limits"].items():
            self._children[key] = self._children.get(key, 0) + count

    def receipt(self):
        return SearchReceipt(self.limit, self.spent, tuple(sorted(self._stops)), tuple(sorted(self._children.items())))

    def snapshot(self):
        return self.receipt().snapshot()


@dataclass(slots=True)
class SearchLedger:
    """Reserve lanes before search so cache order cannot change results."""
    limit: int
    stages: dict[str, SearchBudget] = field(default_factory=dict)

    def reserve(self, name, limit):
        if name in self.stages or sum(lane.limit for lane in self.stages.values()) + limit > self.limit:
            raise ValueError("搜索阶段配置超出请求总预算")
        lane = SearchBudget(limit)
        self.stages[name] = lane
        return lane

    def snapshot(self):
        combined = SearchBudget(self.limit)
        for lane in self.stages.values():
            combined.absorb(lane.snapshot())
        return {**combined.snapshot(), "stages": {name: lane.snapshot() for name, lane in self.stages.items()}}
