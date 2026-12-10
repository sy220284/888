"""Bounded exact child-leg audit on one immutable minute chart."""

from collections import Counter
from itertools import pairwise

from app.indicators.elliott_grammar import child_templates


def audit_simple_children(witnesses, resolve, *, budget, prioritize_shared=False):
    """Resolve Z/F dependencies once per coordinate, child slot and chart.

    Every search attempt is charged, including retries. A bounded negative
    never rules out a candidate. This checks standalone child legs, not
    whether a native root grammar visits the same joint partition.
    """
    jobs, job_ids, paths = [], {}, []
    for family, path in witnesses:
        (template,) = child_templates(family, 3)
        dependencies = []
        for options, (start, end) in zip(template, pairwise(path), strict=True):
            key = (options, start, end)
            if key not in job_ids:
                job_ids[key] = len(jobs)
                jobs.append({"families": options, "start": start, "end": end, "status": "not_searched",
                             "attempts": []})
            dependencies.append(job_ids[key])
        paths.append({"family": family, "jobs": dependencies})

    def state(path):
        statuses = {jobs[i]["status"] for i in path["jobs"]}
        if "absent" in statuses:
            return "no_child_on_tested_axis"
        if statuses == {"supported"}:
            return "verified_at_declared_pivot_grain"
        return "unresolved"

    spent = 0
    # First cover cheap and frequently shared dependencies. Then spend
    # the remaining allowance on necessary unresolved legs only.
    first_cap = max(1, budget // max(1, 2 * len(jobs)))
    for phase in range(2):
        scheduled = set()
        while spent < budget:
            pending = Counter(i for path in paths if state(path) == "unresolved"
                              for i in path["jobs"] if i not in scheduled and
                              (jobs[i]["status"] == "not_searched" or
                               (phase and jobs[i]["status"] == "bounded" and jobs[i]["attempts"][-1]["retryable"])))
            if not pending:
                break
            i = min(pending, key=lambda j: (-pending[j], jobs[j]["end"].index - jobs[j]["start"].index, j))
            scheduled.add(i)
            job = jobs[i]
            remaining = budget - spent
            cap = min(first_cap, remaining) if not phase else max(1, remaining // len(pending))
            if phase and prioritize_shared and pending[i] > 1:
                # A common disproof can settle several witnesses. Still
                # leave at least half of this allowance for alternatives.
                cap = max(cap, remaining // 2)
            if job["attempts"] and cap <= job["attempts"][-1]["limit"]:
                continue
            result = resolve(job["families"], job["start"], job["end"], cap)
            if not 0 <= result["spent"] <= cap:
                raise ValueError("child search charge exceeds its allowance")
            spent += result["spent"]
            job["status"] = result["status"]
            job["attempts"].append({"limit": cap, "retryable": True, **result})

    return {"scope": "standalone_exact_child_legs_on_one_chart", "limit": budget, "spent": spent,
            "references": sum(len(p["jobs"]) for p in paths), "unique_jobs": len(jobs),
            "jobs": jobs, "witnesses": [{**p, "status": state(p)} for p in paths]}
