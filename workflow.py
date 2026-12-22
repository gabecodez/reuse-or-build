import json
from pathlib import Path
from datetime import datetime, timezone
from agent_choice import decide, discover, estimate, number


def shortlist(plan, kind, query):
    result = decide(plan)
    if result["action"] != "search":
        return {"decision": result, "queried": False}
    candidates = discover(query, kind)
    if not candidates:
        return {"decision": result, "queried": True, "matches": []}
    draft = dict(plan)
    draft["reuse"] = list(plan.get("reuse", []))
    spent = draft.pop("search")
    if "max_hours" in draft:
        draft["max_hours"] -= estimate(spent, plan["hourly_cost"])[0]
    if "max_cost" in draft:
        draft["max_cost"] -= estimate(spent, plan["hourly_cost"])[1]
    for c in candidates:
        draft["reuse"].append(dict(c, name=c["name"] or c["source"], hours=None,
            failure_probability=None, compatible=False, security_reviewed=False, evidence=""))
    return {"decision": result, "queried": True, "draft": draft}


def analyze(plan):
    from copy import deepcopy
    base = decide(plan)
    scenarios = []
    for label, group in [("build overrun", "build"), ("integration overrun", "reuse"),
                         ("higher failure risk", "risk")]:
        copy = deepcopy(plan)
        if group == "build":
            copy["build"]["hours"] *= 1.5
        for item in copy.get("reuse", []):
            if group == "reuse":
                item["hours"] *= 1.5
            if group == "risk":
                item["failure_probability"] = min(1, item["failure_probability"] + .2)
        r = decide(copy)
        scenarios.append(dict(scenario=label, action=r["action"], selected=r["selected"],
            changed=(r["action"], r["selected"]) != (base["action"], base["selected"])))
    return dict(decision=base, scenarios=scenarios, sensitive=any(s["changed"] for s in scenarios))


def record(plan, hours, fees, failed, path):
    result = decide(plan)
    if not result["selected"]:
        raise ValueError("record a completed build or reuse decision")
    if failed and result["action"] != "reuse":
        raise ValueError("fallback requires reuse")
    actual = estimate(dict(hours=hours, fees=fees), plan["hourly_cost"])
    row = next(x for x in result["options"] if x["name"] == result["selected"])
    entry = dict(date=datetime.now(timezone.utc).isoformat(), action=result["action"],
        selected=result["selected"], predicted=row["expected_cost"], actual=actual[1],
        hours=hours, fallback=failed)
    with Path(path).open("a", encoding="utf8") as f:
        f.write(json.dumps(entry, allow_nan=False) + "\n")
    return entry


def stats(path):
    groups = {}
    for line in Path(path).read_text(encoding="utf8").splitlines():
        e = json.loads(line)
        g = groups.setdefault(e["action"], dict(count=0, predicted=0, actual=0, fallbacks=0))
        g["count"] += 1
        g["predicted"] += e["predicted"]
        g["actual"] += e["actual"]
        g["fallbacks"] += e["fallback"]
    for g in groups.values():
        g["cost_multiplier"] = g["actual"]/g["predicted"] if g["predicted"] else None
        g["fallback_rate"] = g["fallbacks"]/g["count"]
    return groups
