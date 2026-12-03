"""连环替代法与目标拆解的精确数值回归（docs/01 §3.2.2 与 §4.3 的算例）。"""
from __future__ import annotations

import unittest

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from growthops.evaluator import Conclusion, chain_replacement, week_funnel_expr
from growthops.targets import Baseline, build_target_tree, cost_per_visit, forecast_visits


class TestChainReplacement(unittest.TestCase):
    def test_docs算例_两周漏斗分解(self):
        """docs/01 §4.3 算例：缺口 -1.74，五因子影响精确到文档数值。"""
        factors = [
            ("leads", 200, 190),
            ("eff", 0.65, 0.62),
            ("intent", 0.30, 0.31),
            ("invite", 0.55, 0.57),
            ("visit", 0.78, 0.72),
        ]
        r = chain_replacement(factors, week_funnel_expr(include_dormant=False))
        self.assertAlmostEqual(r["base"], 16.731, places=3)
        self.assertAlmostEqual(r["new"], 14.987, places=3)
        self.assertAlmostEqual(r["impacts"]["leads"], -0.84, places=2)
        self.assertAlmostEqual(r["impacts"]["eff"], -0.73, places=2)
        self.assertAlmostEqual(r["impacts"]["intent"], 0.51, places=2)
        self.assertAlmostEqual(r["impacts"]["invite"], 0.57, places=2)
        self.assertAlmostEqual(r["impacts"]["visit"], -1.25, places=2)
        # 总量校验：各因子影响之和 == 实际缺口
        self.assertAlmostEqual(r["check"], 0.0, places=6)
        self.assertAlmostEqual(sum(r["impacts"].values()), r["total"], places=6)

    def test_含沉睡池的七因子分解守恒(self):
        factors = [
            ("leads", 800, 780), ("eff", 0.65, 0.63), ("intent", 0.30, 0.32),
            ("dormant", 500, 520), ("wake", 0.05, 0.09),
            ("invite", 0.55, 0.60), ("visit", 0.78, 0.82),
        ]
        r = chain_replacement(factors, week_funnel_expr(include_dormant=True))
        self.assertAlmostEqual(r["check"], 0.0, places=6)


class TestTargets(unittest.TestCase):
    def setUp(self):
        self.b = Baseline(leads_per_month=800, lead_unit_cost=40, eff_rate=0.65,
                          intent_rate=0.30, dormant_pool=500, wake_rate=0.05,
                          invite_rate=0.55, visit_rate=0.78)

    def test_docs算例_基线预测78人(self):
        self.assertAlmostEqual(forecast_visits(self.b), 77.649, places=2)

    def test_docs算例_杠杆组合106人_成本443超红线(self):
        tree = build_target_tree(100, 300, self.b,
                                 levers_max={"wake_rate": 0.09, "invite_rate": 0.62,
                                             "visit_rate": 0.85})
        self.assertAlmostEqual(tree["combined_forecast_visits"], 105.9, places=0)
        self.assertFalse(tree["cost_check"]["pass"])
        self.assertAlmostEqual(tree["cost_check"]["per_visit_cost"], 443.8, places=0)
        # 诚实路径：给出 A/B/C 修订选项而非硬凑
        opts = tree["cost_check"]["revision_options"]
        self.assertEqual([o["option"] for o in opts], ["A", "B", "C"])
        self.assertAlmostEqual(opts[1]["per_visit_cost"], 361, places=0)
        self.assertAlmostEqual(opts[2]["per_visit_cost"], 320, places=0)

    def test_成本可行时不触发修订(self):
        cheap = Baseline(leads_per_month=800, lead_unit_cost=15, eff_rate=0.65,
                         intent_rate=0.30, dormant_pool=500, wake_rate=0.05,
                         invite_rate=0.55, visit_rate=0.78)
        tree = build_target_tree(100, 300, cheap,
                                 levers_max={"wake_rate": 0.09, "invite_rate": 0.62,
                                             "visit_rate": 0.85})
        self.assertTrue(tree["cost_check"]["pass"])
        self.assertNotIn("revision_options", tree["cost_check"])

    def test_单到店成本公式(self):
        self.assertAlmostEqual(cost_per_visit(self.b, 100), (32000 + 15000) / 100)


class TestConclusionEvidence(unittest.TestCase):
    def test_证据不足3条_拒绝写入(self):
        with self.assertRaises(ValueError):
            Conclusion(factor="visit", impact=-1.25, category="数据问题",
                       root_cause="排班未同步", evidence_metric_group="M07 groupby=weekday",
                       evidence_samples=["L-1021", "L-1088"]).validate()

    def test_缺分组对比_拒绝写入(self):
        with self.assertRaises(ValueError):
            Conclusion(factor="visit", impact=-1.25, category="数据问题",
                       root_cause="排班未同步", evidence_metric_group="",
                       evidence_samples=["L-1", "L-2", "L-3"]).validate()

    def test_三件套齐全_通过(self):
        Conclusion(factor="visit", impact=-1.25, category="数据问题",
                   root_cause="排班未同步", evidence_metric_group="M07 groupby=weekday",
                   evidence_samples=["L-1021", "L-1088", "L-1103"]).validate()


if __name__ == "__main__":
    unittest.main()
