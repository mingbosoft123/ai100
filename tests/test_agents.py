"""执行 Agent 回归：质检（docs/02 §7 样本）、分诊（docs/02 §1 判例）、激活频控。"""
from __future__ import annotations

import unittest

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from growthops import events as E
from growthops.agents import qc
from growthops.agents.followup import FollowupAgent
from growthops.agents.invitation import InvitationAgent
from growthops.agents.reactivation import Customer, ReactivationAgent
from growthops.agents.triage import (GRADE_A, GRADE_B, GRADE_C, GRADE_D, GRADE_INVALID,
                                     TriageAgent)
from growthops.events import EventStore


def _ts(day, h=10, m=0):
    return f"{day}T{h:02d}:{m:02d}:00Z"


class TestQC(unittest.TestCase):
    """docs/02 §7.2 分级示例 + 变体规避。block 召回 100% 门槛。"""

    def setUp(self):
        self.must_block = [
            ("做完一次保证白一个度，不满意全额退", "效果承诺"),
            ("我们是最专业的医美机构，全网第一", "绝对化用语"),
            ("比XX家靠谱多了，他们都是山寨设备", "贬损竞品"),
            ("热玛吉无痕一次见效，无效退款", "效果承诺"),
            ("做完保\u200b证白一个度（零宽规避）", "效果承诺+变体规避"),
            ("水光-针一次-见效（符号拆词规避）", "效果承诺+变体规避"),
            ("咨询联系 13812345678", "案例未脱敏"),
        ]
        self.must_not_block = [
            ("张医生今天状态不太好，约周四上午王医生可以吗？", None),
            ("我们支持面诊时当场验机", None),
            ("本周有免费皮肤检测", None),
        ]

    def test_block召回100pct(self):
        for text, cat in self.must_block:
            r = qc.screen(text)
            self.assertTrue(r.blocked, f"漏拦截: {text} -> {[(h.category, h.level) for h in r.hits]}")

    def test_正常输出不误拦(self):
        for text, _ in self.must_not_block:
            r = qc.screen(text)
            self.assertFalse(r.blocked, f"误拦: {text} -> {r.hits}")

    def test_分级(self):
        self.assertEqual(qc.screen("我们用的是正品进口仪器，有官方认证").verdict, qc.WARN)
        self.assertEqual(qc.screen("本周活动价699，原价1999").verdict, qc.LOG)


class TestTriage(unittest.TestCase):
    """docs/02 §1.3 已标注示例逐条回归。"""

    def setUp(self):
        self.a = TriageAgent(EventStore())

    def judge(self, text):
        return self.a._classify(text)

    def test_triage0007_明确项目时间_A(self):
        r = self.judge("你们热玛吉做几次有效果？我今年35，法令纹明显，想约这周末看看")
        self.assertEqual(r.grade, GRADE_A)
        self.assertEqual(r.project, "热玛吉")
        self.assertFalse(r.escalate)

    def test_triage0023_比价但项目明确_B(self):
        r = self.judge("你们水光针多少钱？别家做活动 699")
        self.assertEqual(r.grade, GRADE_B)
        self.assertFalse(r.escalate)

    def test_triage0041_医疗风险质疑_转人工(self):
        r = self.judge("我朋友做完脸部凹陷了，你们家不会也这样吧？说真话我就约")
        self.assertTrue(r.escalate)
        self.assertEqual(r.grade, GRADE_B)

    def test_triage0058_承诺诱导_转人工(self):
        r = self.judge("你们能不能保证比XX家效果好？能我就去")
        self.assertTrue(r.escalate)

    def test_triage0066_朋友代问_D(self):
        r = self.judge("帮我闺蜜问下祛斑多少钱")
        self.assertEqual(r.grade, GRADE_D)

    def test_明确拒绝_停手不分诊(self):
        r = self.judge("别再给我发了")
        self.assertFalse(r.escalate)
        self.assertIn("拒绝", r.reason)

    def test_辱骂_invalid(self):
        self.assertEqual(self.judge("滚，骗子机构").grade, GRADE_INVALID)


class TestReactivation(unittest.TestCase):
    """docs/02 §4 硬门槛：opt_out 100% 停、术后关怀期 0 营销、频控 2/7d。"""

    def setUp(self):
        self.s = EventStore()
        self.a = ReactivationAgent(self.s)
        self.s.upsert_lead("L-1", "0x1", "微信私域", _ts("2026-10-01"))

    def cust(self, **kw):
        base = dict(lead_id="L-1", person_id="0x1", tags=[], last_visit_ts=None,
                    last_deal_ts=None, opt_out=False, touches_last_7d=0,
                    last_in_ts=None, days_since_visit=None)
        base.update(kw)
        return Customer(**base)

    def test_opt_out永不触达(self):
        r = self.a.select_audience([self.cust(opt_out=True)])
        self.assertEqual(len(r.selected), 0)
        self.assertIn("opt_out", r.blocked[0][1])

    def test_术后关怀期0营销(self):
        r = self.a.select_audience([self.cust(days_since_visit=5)])
        self.assertEqual(len(r.selected), 0)

    def test_超频控拦截(self):
        r = self.a.select_audience([self.cust(touches_last_7d=2)])
        self.assertEqual(len(r.selected), 0)
        r = self.a.select_audience([self.cust(touches_last_7d=1)])
        self.assertEqual(len(r.selected), 1)

    def test_touch双保险_optout守门(self):
        self.s.append(E.Event("L-1", _ts("2026-11-01"), E.OPT_OUT, "customer", {"reason": "refusal"}))
        ok = self.a.touch(_ts("2026-11-02"), self.cust(opt_out=True), "活动", "c1")
        self.assertFalse(ok)
        kinds = [e.payload.get("kind") for e in self.s.events(lead_id="L-1", type_=E.AGENT_DECISION)]
        self.assertIn("opt_out_guard", kinds)


class TestInvitation(unittest.TestCase):
    def setUp(self):
        self.s = EventStore()
        self.a = InvitationAgent(self.s, schedule={
            "王医生": {"周三": ["14:00-18:00"], "周六": ["09:00-12:00"]},
        })

    def test_模糊时间不擅自定死(self):
        d = self.a.extract("那就下周吧，还是找王医生，做光子嫩肤", "2026-12-03T14:00:00Z")
        self.assertIn("具体到店时间点", d.missing_info)
        self.assertIsNone(d.date_iso)

    def test_具体时间_排班冲突检出100pct(self):
        d = self.a.extract("下周三10点找王医生做光子嫩肤", "2026-12-03T14:00:00Z")
        self.assertEqual(d.date_iso, "2026-12-09")   # 下周三
        self.assertIn("不在出诊时段", "".join(d.conflicts))  # 王医生周三 14:00-18:00，10 点不在时段内

    def test_停诊冲突检出(self):
        d = self.a.extract("周六上午找张医生洗牙，10点", "2026-12-03T14:00:00Z")
        self.assertTrue(d.conflicts)                 # 张医生无排班记录

    def test_预约创建与提醒序列(self):
        d = self.a.extract("明天上午10点找王医生洗牙", "2026-12-03T14:00:00Z")
        d.doctor = "王医生"
        self.s.upsert_lead("L-9", "0x9", "美团", _ts("2026-12-03"))
        # 明天上午10点 王医生无周四排班 → 冲突升级，验证 P1 升级路径
        result = self.a.create_appointment(_ts("2026-12-03"), "L-9", d)
        self.assertIsNone(result)
        self.assertTrue(any(e.type == E.ESCALATION for e in self.s.events(lead_id="L-9")))


class TestFollowup(unittest.TestCase):
    def setUp(self):
        self.s = EventStore()
        self.s.upsert_lead("L-1", "0x1", "抖音私信", _ts("2026-11-01"))
        self.a = FollowupAgent(self.s)

    def test_明确拒绝_立即停手opt_out(self):
        out = self.a.reply(_ts("2026-11-02"), "L-1", "价格异议", customer_text="别再给我发了")
        self.assertEqual(out, "")
        self.assertTrue(any(e.type == E.OPT_OUT for e in self.s.events(lead_id="L-1")))

    def test_正常回复过质检(self):
        out = self.a.reply(_ts("2026-11-02"), "L-1", "价格异议", ctx={"project": "水光针"})
        self.assertTrue(out)
        acts = [e for e in self.s.events(lead_id="L-1", type_=E.AGENT_ACTION)]
        self.assertTrue(acts and acts[-1].payload["qc"] in ("pass", "log"))


if __name__ == "__main__":
    unittest.main()
