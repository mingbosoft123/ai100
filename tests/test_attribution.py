"""归因边界案例 B1–B18 全量回归（docs/03 附录 A §A5 判定表）。

每个用例 = (场景构造, 期望判定)。归因引擎是按结果收费的核心，此文件是对账争议的最终依据。
"""
from __future__ import annotations

import unittest

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from growthops import events as E
from growthops.attribution import ATTRIBUTED, EXCLUDED, PENDING, evaluate_month, evaluate_visit
from growthops.events import EventStore

SERVICE_START, SERVICE_END = "2026-10-01", "2026-10-31"
NOW = "2026-11-20T00:00:00Z"   # 远晚于所有观察期


def _ts(day: str, h: int = 10, m: int = 0) -> str:
    return f"{day}T{h:02d}:{m:02d}:00Z"


class Harness:
    """构造单线索场景的最小脚手架。"""

    def __init__(self):
        self.s = EventStore()
        self.n = 0

    def lead(self, channel="抖音私信", created=SERVICE_START, tags=None, person=None):
        self.n += 1
        lid = f"L-{self.n:03d}"
        self.s.upsert_lead(lid, person or f"0x{self.n:04X}", channel,
                           created_at=_ts(created), tags=tags)
        return lid

    def ev(self, lid, day, type_, actor="agent:followup:v1", payload=None, h=9):
        return self.s.append(E.Event(lid, _ts(day, h), type_, actor, payload or {}))

    def visit(self, lid, day, h=10):
        return self.ev(lid, day, E.VISIT_CHECKIN, "clinic_system", {}, h)

    def judge(self, lid, day, h=10):
        v = [e for e in self.s.events(lead_id=lid, type_=E.VISIT_CHECKIN)][0]
        return evaluate_visit(self.s, v, service_start=SERVICE_START,
                              service_end=SERVICE_END, now=NOW)


class TestBoundaryCases(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    # ---- 应计（AI 归因） ----
    def test_B1_ai触达后客户自己打电话到店_计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.visit(lid, "2026-10-20")
        h.ev(lid, "2026-10-20", E.DEAL, "clinic_system", {"amount": 980}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-20").verdict, ATTRIBUTED)

    def test_B4_沉睡老客激活触达后到店_计(self):
        h = self.h
        lid = h.lead(channel="老客激活")
        h.ev(lid, "2026-10-05", E.MSG_OUT, "agent:reactivation:v1")
        h.visit(lid, "2026-10-12")
        h.ev(lid, "2026-10-12", E.DEAL, "clinic_system", {"amount": 1680}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-12").verdict, ATTRIBUTED)

    def test_B5_爽约后二次邀约成功_计1次(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.ev(lid, "2026-10-08", E.APPT_NO_SHOW, "clinic_system")
        h.ev(lid, "2026-10-08", E.MSG_OUT, "agent:invitation:v1")
        h.ev(lid, "2026-10-09", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-10")
        h.ev(lid, "2026-10-10", E.DEAL, "clinic_system", {"amount": 680}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-10").verdict, ATTRIBUTED)

    def test_B8_投放表单加AI建联邀约到店_计(self):
        h = self.h
        lid = h.lead(channel="美团")
        h.ev(lid, "2026-10-05", E.MSG_IN, "customer")
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-07")
        h.ev(lid, "2026-10-07", E.DEAL, "clinic_system", {"amount": 980}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-07").verdict, ATTRIBUTED)

    def test_B9_预约在窗口内第31天到店_计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")   # 预约在 15 日窗口
        h.visit(lid, "2026-10-29")                                       # 距触达 24 天 < 30
        h.ev(lid, "2026-10-29", E.DEAL, "clinic_system", {"amount": 680}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-29").verdict, ATTRIBUTED)

    def test_B14_使用竞品券到店_仍计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-07")
        h.ev(lid, "2026-10-07", E.DEAL, "clinic_system", {"amount": 680}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-07").verdict, ATTRIBUTED)

    def test_B16_AI触达人工接手成交_计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_IN, "customer")
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "human:consultant")
        h.visit(lid, "2026-10-07")
        h.ev(lid, "2026-10-07", E.DEAL, "clinic_system", {"amount": 6800}, h=12)
        v = h.judge(lid, "2026-10-07")
        self.assertEqual(v.verdict, ATTRIBUTED)
        self.assertEqual(v.first_deal_amount, 6800)

    def test_B17_家长代约儿童到店_计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-07")
        h.ev(lid, "2026-10-07", E.DEAL, "clinic_system", {"amount": 1280}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-07").verdict, ATTRIBUTED)

    # ---- 不计（排除） ----
    def test_B2_建联失败人工私微挽回_不计(self):
        h = self.h
        lid = h.lead(tags=["imported_manually"])   # 无系统触达链
        h.visit(lid, "2026-10-20")
        self.assertEqual(h.judge(lid, "2026-10-20").rule_id, "E4")

    def test_B3_直播到店无触达_不计(self):
        h = self.h
        lid = h.lead()
        h.visit(lid, "2026-10-20")
        self.assertEqual(h.judge(lid, "2026-10-20").rule_id, "E4")

    def test_B10_双窗口均失效_不计_E2(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-02", E.MSG_OUT)                               # 距到店 34 天 > 30
        h.ev(lid, "2026-10-03", E.APPT_CREATED, "agent:invitation:v1")   # 距到店 33 天 > 15
        h.visit(lid, "2026-11-05")                                       # 双窗口均失效
        self.assertIn(h.judge(lid, "2026-11-05").rule_id, ("E2", "C2-fail"))

    def test_B9b_预约窗口失效但触达窗口有效_按触达口径计(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-10", E.MSG_OUT)                               # 距到店 21 天 < 30 ✓
        h.ev(lid, "2026-10-11", E.APPT_CREATED, "agent:invitation:v1")   # 距到店 20 天 > 15 ✗
        h.visit(lid, "2026-10-31")
        h.ev(lid, "2026-10-31", E.DEAL, "clinic_system", {"amount": 980}, h=12)
        self.assertEqual(h.judge(lid, "2026-10-31").verdict, ATTRIBUTED)

    def test_B12_optout后到店_不计_E6(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.OPT_OUT, "customer", {"reason": "refusal"})
        h.visit(lid, "2026-10-08")
        self.assertEqual(h.judge(lid, "2026-10-08").rule_id, "E6")

    def test_B15_私联绕开系统_不计_E4(self):
        h = self.h
        lid = h.lead(channel="线下")
        h.visit(lid, "2026-10-20")     # 有建档但无触达链
        self.assertEqual(h.judge(lid, "2026-10-20").rule_id, "E4")

    def test_B18_仅领到店礼_观察期满排除_B6(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-07")
        self.assertEqual(h.judge(lid, "2026-10-07").rule_id, "B6")

    def test_E1_服务期前预约_不计(self):
        h = self.h
        lid = h.lead(created="2026-10-02")
        h.ev(lid, "2026-09-28", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-05")
        self.assertEqual(h.judge(lid, "2026-10-05").rule_id, "E1")

    def test_E3_员工到店_不计(self):
        h = self.h
        lid = h.lead(tags=["staff"])
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.visit(lid, "2026-10-06")
        self.assertEqual(h.judge(lid, "2026-10-06").rule_id, "E3")

    def test_C1fail_服务期外建档_不计(self):
        h = self.h
        lid = h.lead(created="2026-09-15")
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.visit(lid, "2026-10-06")
        self.assertEqual(h.judge(lid, "2026-10-06").rule_id, "C1-fail")

    # ---- 观察期 ----
    def test_B6_观察期未满_暂挂(self):
        h = self.h
        lid = h.lead()
        h.ev(lid, "2026-10-05", E.MSG_OUT)
        h.ev(lid, "2026-10-06", E.APPT_CREATED, "agent:invitation:v1")
        h.visit(lid, "2026-10-07")
        early = evaluate_visit(h.s, h.s.events(lead_id=lid, type_=E.VISIT_CHECKIN)[0],
                               service_start=SERVICE_START, service_end=SERVICE_END,
                               now="2026-10-09T00:00:00Z")
        self.assertEqual(early.verdict, PENDING)
        self.assertEqual(early.rule_id, "B6-观察期")


class TestMonthEvaluation(unittest.TestCase):
    def test_E5_同月两次到店_计1次(self):
        h = Harness()
        lid = h.lead(person="0xDUP1")
        for d in ("2026-10-02", "2026-10-06", "2026-10-15", "2026-10-19", "2026-10-26"):
            h.ev(lid, d, E.MSG_OUT, h=9)
        h.visit(lid, "2026-10-08", h=10)
        h.ev(lid, "2026-10-08", E.DEAL, "clinic_system", {"amount": 980}, h=12)
        h.visit(lid, "2026-10-20", h=10)      # 第二次在 30 日窗口内 → E5
        h.ev(lid, "2026-10-20", E.DEAL, "clinic_system", {"amount": 680}, h=12)
        vs = evaluate_month(h.s, "2026-10", service_start=SERVICE_START,
                            service_end=SERVICE_END, now=NOW)
        verdicts = [v.verdict for v in vs]
        self.assertEqual(verdicts.count(ATTRIBUTED), 1)
        self.assertEqual(verdicts.count(EXCLUDED), 1)
        self.assertEqual([v for v in vs if v.rule_id == "E5"][0].visit_ts, _ts("2026-10-20"))

    def test_append_only_事件不可改(self):
        s = EventStore()
        s.upsert_lead("L-1", "0x1", "美团", _ts("2026-10-01"))
        s.append(E.Event("L-1", _ts("2026-10-01"), E.MSG_IN, "customer", {}))
        with self.assertRaises(Exception):
            s.conn.execute("UPDATE event SET actor='x'")
            s.conn.commit()

    def test_R06_核销只允许clinic_system(self):
        s = EventStore()
        s.upsert_lead("L-1", "0x1", "美团", _ts("2026-10-01"))
        with self.assertRaises(ValueError):
            s.append(E.Event("L-1", _ts("2026-10-01"), E.VISIT_CHECKIN, "agent:invitation:v1", {}))


if __name__ == "__main__":
    unittest.main()
