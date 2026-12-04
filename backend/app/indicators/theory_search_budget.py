"""Deterministic search accounting, shared by the theory orchestrator and engines."""
from dataclasses import dataclass, field


@dataclass(slots=True)
class SearchBudget:
    limit: int
    spent: int = 0
    exhausted: bool = False

    def __post_init__(self):
        if self.limit < 0:
            raise ValueError("搜索预算不能为负")

    @property
    def remaining(self):
        return self.limit - self.spent

    def charge(self, units=1):
        if units < 0:
            raise ValueError("搜索消耗不能为负")
        if units > self.remaining:
            self.exhausted = True
            return False
        self.spent += units
        return True

    def record(self, spent, exhausted=False):
        if not self.charge(spent):
            raise ValueError("搜索引擎超出本段预算")
        self.exhausted |= exhausted

    def snapshot(self):
        return {"budget": self.limit, "spent": self.spent, "exhausted": self.exhausted}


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
        return {"budget": self.limit, "spent": sum(lane.spent for lane in self.stages.values()),
                "exhausted": any(lane.exhausted for lane in self.stages.values()),
                "stages": {name: lane.snapshot() for name, lane in self.stages.items()}}
