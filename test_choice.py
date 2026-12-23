import json
import unittest
from pathlib import Path
from agent_choice import decide


class Decisions(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(Path(__file__).with_name("example.json").read_text())
        self.item = self.plan["reuse"][0]

    def test_reuse(self):
        result = decide(self.plan)
        self.assertEqual(result["action"], "reuse")
        self.assertEqual(result["savings_vs_build"], 218)

    def test_fallback_cost(self):
        self.item["failure_probability"] = 1
        self.assertEqual(decide(self.plan)["action"], "build")

    def test_checks(self):
        for key in ["license", "source", "compatible", "security_reviewed", "evidence"]:
            with self.subTest(key=key):
                value = self.item.pop(key)
                self.assertEqual(decide(self.plan)["action"], "build")
                self.item[key] = value

    def test_deadline(self):
        self.plan["max_hours"] = 8
        self.assertEqual(decide(self.plan)["action"], "build")
        self.plan["max_hours"] = 4
        self.assertEqual(decide(self.plan)["action"], "review")

    def test_search(self):
        s = self.plan["search"] = dict(hours=.25, hit_probability=.8, hit=dict(hours=1))
        self.assertEqual(decide(self.plan)["action"], "search")
        s["hit_probability"] = .01
        self.assertEqual(decide(self.plan)["action"], "reuse")

    def test_invalid(self):
        self.item["failure_probability"] = 2
        with self.assertRaises(ValueError):
            decide(self.plan)

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(Path(__file__).with_name("example.json").read_text())

    def test_cost_cap(self):
        self.plan["max_cost"] = 500
        self.assertEqual(decide(self.plan)["action"], "build")
        self.plan["max_cost"] = 400
        self.assertEqual(decide(self.plan)["action"], "review")

    def test_sensitivity(self):
        import workflow
        self.assertTrue(workflow.analyze(self.plan)["sensitive"])
        self.assertEqual(self.plan["reuse"][0]["hours"], 2)

    def test_shortlist(self):
        import workflow
        from unittest.mock import patch
        with patch("workflow.discover", return_value=[dict(name="lib",source="demo")]) as find:
            self.assertFalse(workflow.shortlist(self.plan,"npm","lib")["queried"])
            find.assert_not_called()
            plan = json.loads(Path(__file__).with_name("search.json").read_text())
            draft = workflow.shortlist(plan,"npm","lib")["draft"]
            self.assertEqual(draft["max_hours"],9.5)
            self.assertFalse(draft["reuse"][0]["compatible"])
            self.assertNotIn("search",draft)

    def test_history(self):
        import workflow
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"history"
            workflow.record(self.plan, 8, 10, True, path)
            stats = workflow.stats(path)["reuse"]
            self.assertEqual(stats["actual"],490)
            self.assertEqual(stats["fallback_rate"],1)

class CalibrationTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name)/"log"
        self.plan = json.loads(Path(__file__).with_name("example.json").read_text())
        self.plan["cohort"] = "web"

    def test_small_sample_and_scope(self):
        import workflow
        for cohort in ["web","web","other","other"]:
            workflow.record(dict(self.plan,cohort=cohort),8,10,True,self.log)
        result = workflow.calibrate(self.plan,self.log)
        self.assertEqual(result["observations"],2)
        self.assertEqual(result["original"],result["decision"])

    def test_overrun_changes_winner(self):
        import workflow
        for _ in range(3):
            workflow.record(self.plan,5,10,False,self.log)
        result = workflow.calibrate(self.plan,self.log)
        self.assertTrue(result["changed"])
        self.assertEqual(result["decision"]["action"],"build")
        self.assertEqual(result["changes"][1]["hours_multiplier"],1.375)
        self.assertEqual(self.plan["reuse"][0]["hours"],2)
        with self.assertRaises(ValueError):
            workflow.calibrate(result["plan"],self.log)

    def test_no_double_counting(self):
        import workflow
        for _ in range(3):
            workflow.record(self.plan,10,10,True,self.log)
        result = workflow.calibrate(self.plan,self.log)
        self.assertEqual(result["changes"][1]["adjusted"],.4375)
        self.assertEqual(result["changes"][1]["effort_samples"],0)

    def test_preserve_raw_estimate(self):
        import workflow
        self.plan["max_hours"]=20
        for _ in range(3):
            workflow.record(self.plan,5,10,False,self.log)
        adjusted=workflow.calibrate(self.plan,self.log)["plan"]
        row=workflow.record(adjusted,4,10,False,self.log)
        self.assertEqual(row["baseline_hours"],2.5)

class PortfolioTests(unittest.TestCase):
    def setUp(self):
        self.project = json.loads(Path(__file__).with_name("project.json").read_text())

    def test_shared_limits(self):
        from portfolio import portfolio
        r = portfolio(self.project)
        self.assertEqual(r["selected"], {"charts":"build", "icons":"demo-icons"})
        self.assertAlmostEqual(r["expected_cost"],565.3)
        self.assertEqual(r["worst_cost"],946)
        self.assertEqual(portfolio(dict(self.project,max_hours=13))["action"],"review")

    def test_token_costs(self):
        from agent_choice import estimate
        build = self.project["tasks"]["charts"]["build"]
        self.assertEqual(estimate(build,60),(7,423))
        build["tokens"]["cached"] = dict(count=-1,per_million=1)
        with self.assertRaises(ValueError):
            estimate(build,60)

    def test_threshold(self):
        row=decide(self.project["tasks"]["icons"])["options"][1]
        self.assertAlmostEqual(row["break_even_failure_probability"],323/423)

    def test_record_project_choice(self):
        import workflow, tempfile
        plan=self.project["tasks"]["charts"]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"history"
            self.assertEqual(workflow.record(plan,7,3,False,path,"build")["predicted"],423)
            plan["allowed_licenses"]=[]
            with self.assertRaises(ValueError):
                workflow.record(plan,7,3,False,path,"demo-library")

    def test_matches_exhaustive(self):
        import itertools
        from portfolio import portfolio
        tasks=self.project["tasks"]
        pairs=list(itertools.product(*(decide(p)["options"] for p in tasks.values())))
        for cap in range(800,1201,10):
            allowed=[sum(x["expected_cost"] for x in pair) for pair in pairs
                     if sum(x["worst_cost"] for x in pair)<=cap]
            self.assertEqual(portfolio(dict(self.project,max_cost=cap)).get("expected_cost"),
                             min(allowed,default=None))
