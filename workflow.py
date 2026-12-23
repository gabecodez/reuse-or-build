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


def record(plan, hours, fees, failed, path, selected=None):
    result = decide(plan)
    if selected is not None:
        if not any(r["name"] == selected and not r["excluded"] for r in result["options"]):
            raise ValueError("selected option must be eligible")
        result.update(selected=selected, action="build" if selected == "build" else "reuse")
    if not result["selected"]:
        raise ValueError("record a completed build or reuse decision")
    if failed and result["action"] != "reuse":
        raise ValueError("fallback requires reuse")
    actual = estimate(dict(hours=hours, fees=fees), plan["hourly_cost"])
    row = next(x for x in result["options"] if x["name"] == result["selected"])
    chosen = plan["build"] if result["action"] == "build" else next(
        i for i in plan["reuse"] if i["name"] == result["selected"])
    raw = number(plan.get("_baseline", {}), result["selected"], estimate(chosen, 0)[0])
    entry = dict(cohort=plan.get("cohort", "default"), baseline_hours=raw, date=datetime.now(timezone.utc).isoformat(), action=result["action"],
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

def calibrate(plan, path):
    """Blend comparable observations with five prior observations per estimate."""
    from copy import deepcopy
    original = decide(plan)
    if "_baseline" in plan:
        raise ValueError("calibrate the original plan only")
    cohort = plan.get("cohort", "default")
    if not isinstance(cohort, str) or not cohort.strip():
        raise ValueError("provide a nonempty cohort name")
    history = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("cohort", "default") != cohort:
            continue
        if entry["action"] not in ("build", "reuse") or type(entry["fallback"]) != bool:
            raise ValueError("invalid history entry")
        history.append(entry)
    adjusted = deepcopy(plan)
    baseline = {}
    changes = []
    for name, item in [("build", adjusted["build"])] + [
            (i["name"], i) for i in adjusted.get("reuse", [])]:
        action = "build" if name == "build" else "reuse"
        rows = [r for r in history if r["action"] == action]
        ratios = []
        for r in rows:
            if r["fallback"] or not number(r, "baseline_hours", 0):
                continue
            ratio = number(r, "hours") / r["baseline_hours"]
            ratios.append(max(.25, min(4, ratio)))
        n = len(ratios)
        factor = (5 + sum(ratios))/(5 + n) if n >= 3 else 1
        baseline[name] = estimate(item, 0)[0]
        item["hours"] *= factor
        if "maintenance_hours" in item:
            item["maintenance_hours"] *= factor
        change = dict(name=name, effort_samples=n, hours_multiplier=factor)
        if action == "reuse":
            prior = item["failure_probability"]
            if len(rows) >= 3:
                item["failure_probability"] = (5*prior + sum(r["fallback"] for r in rows))/(5+len(rows))
            change.update(risk_samples=len(rows), prior=prior, adjusted=item["failure_probability"])
        changes.append(change)
    adjusted["_baseline"] = baseline
    result = decide(adjusted)
    changed = any(original[k] != result[k] for k in ("action", "selected"))
    return dict(cohort=cohort, observations=len(history), changes=changes,
                original=original, decision=result, changed=changed, plan=adjusted)
