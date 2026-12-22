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
