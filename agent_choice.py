"""JSON CLI for build, discovery and reuse decisions."""
import argparse
import json
import math
import sys
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen


def number(obj, key, default=None):
    value = obj.get(key, default)
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{key} must be a nonnegative finite number")
    return value


def probability(obj, key):
    p = number(obj, key)
    if p > 1:
        raise ValueError(f"{key} exceeds 1")
    return p


def model_cost(option):
    usage = option.get("tokens", {})
    if not isinstance(usage, dict) or usage.keys() - {"input", "output", "cached"}:
        raise ValueError("tokens accepts input, output and cached groups")
    total = 0
    for group in usage.values():
        total += number(group, "count") / 1_000_000 * number(group, "per_million")
    return total


def estimate(option, rate):
    hours = number(option, "hours") + number(option, "maintenance_hours", 0)
    return hours, hours * rate + number(option, "fees", 0) + model_cost(option)


def decide(plan):
    if not isinstance(plan.get("allowed_licenses", []), list):
        raise ValueError("allowed_licenses must be a list")
    budget = number(plan, "max_cost", sys.float_info.max)
    rate = number(plan, "hourly_cost")
    bh, bc = estimate(plan["build"], rate)
    limit = number(plan, "max_hours", sys.float_info.max)
    rows = []

    def record(name, cost, hours, worst, reasons, worst_cost):
        if worst_cost > budget:
            reasons.append("cost limit exceeded")
        if worst > limit:
            reasons.append("time limit exceeded")
        rows.append(dict(name=name, expected_cost=cost, expected_hours=hours,
                         worst_hours=worst, worst_cost=worst_cost, excluded=reasons))

    record("build", bc, bh, bh, [], bc)
    rows[-1]["direct_model_cost"] = model_cost(plan["build"])
    names = {"build"}
    for item in plan.get("reuse", []):
        name = item["name"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("provide distinct option names")
        names.add(name)
        h, c = estimate(item, rate)
        p = probability(item, "failure_probability")
        reasons = []
        for key in ("source", "license", "evidence"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                reasons.append("missing " + key)
        if item.get("license") not in plan.get("allowed_licenses", []):
            reasons.append("license not approved")
        for key in ("compatible", "security_reviewed"):
            if item.get(key) is not True:
                reasons.append("requires " + key)
        record(name, c + p * bc, h + p * bh, h + (bh if p else 0), reasons, c + (bc if p else 0))

        rows[-1].update(direct_model_cost=model_cost(item),
                        break_even_failure_probability=(bc-c)/bc if bc and c <= bc else None)

    eligible = [r for r in rows if not r["excluded"]]
    best = min(eligible, key=lambda r: (r["expected_cost"], r["expected_hours"]), default=None)
    result = dict(action="review", selected=None, options=rows)
    if best:
        result.update(action="build" if best["name"] == "build" else "reuse",
                      selected=best["name"], savings_vs_build=bc-best["expected_cost"])
        if "search" in plan:
            search = plan["search"]
            hours, cost = estimate(search, rate)
            chance = probability(search, "hit_probability")
            hit_hours, hit_cost = estimate(search["hit"], rate)
            gain = chance * max(0, best["expected_cost"] - hit_cost) - cost
            fits = hours + max(hit_hours, best["worst_hours"]) <= limit
            fits = fits and cost + max(hit_cost, best["worst_cost"]) <= budget
            result.update(search_net_value=gain, search_fits=fits)
            if gain > 0 and fits:
                result.update(action="search", fallback=best["name"], selected=None)
    return result


def discover(query, kind):
    if kind == "npm":
        url = "https://registry.npmjs.org/-/v1/search?" + urlencode(dict(text=query, size=5))
    else:
        url = "https://api.openverse.org/v1/images/?" + urlencode(dict(q=query, page_size=5))
    with urlopen(Request(url, headers={"User-Agent": "ReuseOrBuild/1.0 (asset discovery)"}), timeout=12) as response:
        data = json.load(response)
    if kind == "npm":
        return [dict(name=p["name"], version=p["version"], license=p.get("license"),
                     source="https://www.npmjs.com/package/" + quote(p["name"]) + "/v/" + p["version"])
                for p in (entry["package"] for entry in data["objects"])]
    return [dict(name=p["title"], source=p["foreign_landing_url"], creator=p.get("creator"),
                 license=p.get("license"), terms=p.get("license_url")) for p in data["results"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    for name in ("decide", "analyze", "shortlist", "record", "calibrate", "portfolio"):
        cmd = commands.add_parser(name)
        cmd.add_argument("file", help="JSON plan or - for stdin")
        if name == "shortlist":
            cmd.add_argument("kind", choices=["npm", "image"])
            cmd.add_argument("query")
        if name == "calibrate":
            cmd.add_argument("--log", default="outcomes.jsonl")
        if name == "record":
            cmd.add_argument("--selected", help="eligible option actually executed")
            cmd.add_argument("--hours", type=float, required=True)
            cmd.add_argument("--fees", type=float, default=0)
            cmd.add_argument("--fallback", action="store_true")
            cmd.add_argument("--log", default="outcomes.jsonl")
    commands.add_parser("stats").add_argument("--log", default="outcomes.jsonl")

    search = commands.add_parser("find")
    search.add_argument("kind", choices=["npm", "image"])
    search.add_argument("query")
    args = parser.parse_args()
    try:
        import workflow
        if args.command == "stats":
            output = workflow.stats(args.log)
        elif args.command == "find":
            output = {"unverified_candidates": discover(args.query, args.kind)}
        else:
            if args.file == "-":
                plan = json.load(sys.stdin)
            else:
                with open(args.file, encoding="utf-8-sig") as stream:
                    plan = json.load(stream)
            if args.command == "portfolio":
                from portfolio import portfolio
                output = portfolio(plan)
            elif args.command == "calibrate":
                output = workflow.calibrate(plan, args.log)
            elif args.command == "analyze":
                output = workflow.analyze(plan)
            elif args.command == "shortlist":
                output = workflow.shortlist(plan, args.kind, args.query)
            elif args.command == "record":
                output = workflow.record(plan, args.hours, args.fees, args.fallback, args.log, args.selected)
            else:
                output = decide(plan)
        print(json.dumps(output, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

