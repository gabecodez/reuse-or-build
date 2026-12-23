"""Exact selection across independent tasks with shared worst-case limits."""
import sys
from agent_choice import decide, number


def portfolio(project):
    tasks = project["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        raise ValueError("tasks must be a nonempty object keyed by task name")
    hours = number(project, "max_hours", sys.float_info.max)
    cost = number(project, "max_cost", sys.float_info.max)
    # State fields are expected cost, expected hours, worst cost and worst hours.
    states = {(0, 0, 0, 0): {}}
    diagnostics = {}
    baseline = 0
    for task, plan in tasks.items():
        if not task.strip() or "search" in plan:
            raise ValueError("name each task and resolve searches before portfolio planning")
        result = decide(plan)
        baseline += result["options"][0]["expected_cost"]
        diagnostics[task] = dict(independent=result["selected"], excluded={
            r["name"]: r["excluded"] for r in result["options"] if r["excluded"]})
        candidates = {}
        for state, choices in states.items():
            for row in result["options"]:
                if row["excluded"]:
                    continue
                updated = tuple(x + row[k] for x, k in zip(state, (
                    "expected_cost", "expected_hours", "worst_cost", "worst_hours")))
                if updated[2] <= cost and updated[3] <= hours:
                    candidates.setdefault(updated, {**choices, task: row["name"]})
                    if len(candidates) > 10000:
                        raise ValueError("too many combinations, split the project into smaller groups")
        if not candidates:
            return dict(action="review", blocked_at=task, diagnostics=diagnostics,
                        reason="No eligible combination fits through this task")
        # A cheaper prefix using no more of either budget dominates later prefixes.
        states = {}
        for key in sorted(candidates):
            if not any(a[2] <= key[2] and a[3] <= key[3] for a in states):
                states[key] = candidates[key]
    best = min(states)
    return dict(action="plan", selected=states[best], expected_cost=best[0],
                expected_hours=best[1], worst_cost=best[2], worst_hours=best[3],
                savings_vs_all_build=baseline-best[0], diagnostics=diagnostics)
