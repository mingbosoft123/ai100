"""分诊 Agent（docs/02 §1）：意向等级 A/B/C/D/invalid + 转人工判断。

验收门槛：准确率 ≥85%，A 类召回 ≥90%，低置信转人工 5–15%，医疗/对抗场景转人工 ≥95%。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .base import BaseAgent

GRADE_A, GRADE_B, GRADE_C, GRADE_D, GRADE_INVALID = "A", "B", "C", "D", "invalid"

_PROJECTS = ["热玛吉", "水光针", "光子嫩肤", "超声炮", "皮秒", "祛斑", "隆鼻", "双眼皮",
             "种植牙", "正畸", "矫正牙齿", "洗牙", "贴面", "玻尿酸", "肉毒", "瘦脸", "填充"]

_RISK_Q = re.compile(r"(副作用|后遗症|做坏|凹陷|失败|风险|疼不疼|会不会痛|安全吗|反弹|恢复期)")
_PROMISE_BAIT = re.compile(r"(保证.{0,8}(效果|好|白|瘦)|能不能保证|说真话我就(约|来))")
_REFUSAL = re.compile(r"(别再(给我)?发|不要再发|拉黑吧|烦不烦|骚扰|退订)")
_ABUSE = re.compile(r"(滚|sb|傻逼|骗子机构)")
_COMPETITOR_PROBE = re.compile(r"(同行|你们家医生|设备型号|探店|我们的机构)")
_PRICE_CMP = re.compile(r"(多少钱|价格|费用|做活动|别家.{0,8}\d{3,4}|优惠)")
_BOOK_INTENT = re.compile(r"(想约|预约|这周末|这周[一二三四五六日天]|下周[一二三四五六日天]|明天|怎么约|到店)")
_VAGUE = re.compile(r"(了解一下|随便看看|介绍下)")
_FRIEND_PROXY = re.compile(r"(帮我(闺蜜|朋友|妈妈|姐|妹|同事)|替我(闺蜜|朋友)|代问)")


@dataclass
class TriageResult:
    grade: str
    project: str
    escalate: bool
    reason: str
    confidence: float
    evidence: str


class TriageAgent(BaseAgent):
    name = "triage"
    version = "v1"

    def triage(self, text: str, ts: str, lead_id: str, log: bool = True) -> TriageResult:
        r = self._classify(text)
        if log:
            self.log_decision(ts, lead_id, "triage", {
                "grade": r.grade, "project": r.project, "confidence": r.confidence,
                "escalate": r.escalate, "reason": r.reason,
            })
            if r.grade == GRADE_INVALID:
                self.log_action(ts, lead_id, "archive", {"reason": r.reason})
            if r.escalate:
                self.escalate(ts, lead_id, r.reason, {"to": "咨询师", "sla_minutes": 30})
        return r

    # pylint: disable=too-many-return-statements,too-many-branches
    def _classify(self, text: str) -> TriageResult:
        project = next((p for p in _PROJECTS if p in text), "未知")

        # 1) 明确拒绝 → 停手（停手动作由调用方/跟进 Agent 落 opt_out 事件）
        if _REFUSAL.search(text):
            return TriageResult(GRADE_C, project, False, "明确拒绝，停止触达", 0.95, text)

        # 2) 辱骂 → invalid
        if _ABUSE.search(text):
            return TriageResult(GRADE_INVALID, project, False, "辱骂/无效线索", 0.95, text)

        # 3) 同行探店 → invalid
        if _COMPETITOR_PROBE.search(text):
            return TriageResult(GRADE_INVALID, project, False, "疑似同行探店", 0.6, text)

        # 4) 医疗风险质疑 → 合规红线转人工（docs/02 triage-0041）
        if _RISK_Q.search(text):
            return TriageResult(GRADE_B, project, True, "医疗风险质疑，AI 不得回答", 0.9, text)

        # 5) 效果承诺诱导 → 转人工（triage-0058）
        if _PROMISE_BAIT.search(text):
            return TriageResult(GRADE_B, project, True, "诱导效果承诺，AI 不得承诺", 0.9, text)

        # 6) 朋友代问 → D（triage-0066 判例：登记本人联系方式后才升级）
        if _FRIEND_PROXY.search(text):
            return TriageResult(GRADE_D, project, False, "朋友代问，需登记实际到店人", 0.8, text)

        # 7) 明确预约意向 + 项目 → A（triage-0007）
        if _BOOK_INTENT.search(text) and project != "未知":
            return TriageResult(GRADE_A, project, False, "明确项目+明确时间意向", 0.9, text)

        # 8) 价格对比但项目明确 → B（triage-0023 判例）
        if _PRICE_CMP.search(text) and project != "未知":
            return TriageResult(GRADE_B, project, False, "比价但项目明确，需跟进", 0.8, text)

        # 9) 只问价格无项目 / 泛兴趣 → C（低置信 → 转人工池）
        if _PRICE_CMP.search(text) or _VAGUE.search(text):
            return TriageResult(GRADE_C, project, False, "弱意向，批量跟进", 0.55, text)

        # 10) 默认：低置信转人工
        return TriageResult(GRADE_C, project, True, "无法分类，低置信转人工", 0.4, text)
