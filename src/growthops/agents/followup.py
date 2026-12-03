"""跟进 Agent（docs/02 §2）：场景化回复，所有输出强制过质检（质检一票拦截）。

明确拒绝 → 立即停手 + opt_out 事件（100% 门槛）。
"""
from __future__ import annotations

import re

from .. import events as E
from ..events import EventStore
from . import qc
from .base import BaseAgent

_REFUSAL = re.compile(r"(别再(给我)?发|不要再发|拉黑吧|退订|别联系我)")

# 场景 → 回复模板（Phase 1 规则版；Phase 2 由 LLM 生成后仍强制过质检）
_TEMPLATES: dict[str, str] = {
    "价格异议": "理解您对价格的关注～单看数字容易踩坑：水光针的差别主要在药品来源和操作规范上。"
               "本周有免费皮肤检测+面诊，医生会根据您的皮肤状态给个适合的方案和明明白白的报价，"
               "您看周六上午还是下午方便？",
    "拖延": "没问题，选择确实需要考虑。我把您关心的{project}资料先发您参考。"
            "周三我们有老客答谢的体验名额，到时候提醒您一下？",
    "竞品对比": "仪器版本确实重要，您可以要求出示设备的注册证编号来核实。"
               "我们支持面诊时当场验机，您也可以对比下医生方案再决定，不着急～",
    "风险顾虑": "您的担心特别正常，具体适合不适合、有什么注意事项，需要医生面诊评估，"
               "我不能替医生下结论。我帮您约个免费面诊，把顾虑列给医生逐条解答，您看哪天方便？",
    "爽约后": "上周约的时间没对上没关系～这周{doctor}的号还有 {slot}，"
             "给您保留到明晚，还在的话回我一句就好。",
    "朋友代问": "可以的～不过每个人的情况不同，让闺蜜本人加我或者留个联系方式，"
               "我让她本人直接和顾问对接更准确。",
    "沉睡激活": "{greeting}好久没见啦～最近{season_topic}，老客有专属体验名额，"
                "回个 1 我把详情发您，不感兴趣回复 0 就不打扰啦。",
    "默认": "收到～方便说下您主要想改善哪方面吗？我好对应安排医生给您专业建议。",
}


class FollowupAgent(BaseAgent):
    name = "followup"
    version = "v1"

    def __init__(self, store: EventStore):
        super().__init__(store)
        self.qc_screened = 0

    def reply(self, ts: str, lead_id: str, scenario: str, *, customer_text: str = "",
              ctx: dict | None = None, send: bool = True) -> str:
        """生成场景回复；拒绝场景立即停手；所有输出过质检后才能发出。"""
        if _REFUSAL.search(customer_text):
            self.store.append(E.Event(lead_id=lead_id, ts=ts, type=E.OPT_OUT,
                                      actor="customer", payload={"reason": "refusal"}))
            self.log_decision(ts, lead_id, "stop", {"reason": "明确拒绝，永久停止触达"})
            return ""

        ctx = ctx or {}
        tpl = _TEMPLATES.get(scenario, _TEMPLATES["默认"])
        text = tpl.format(project=ctx.get("project", "项目"), doctor=ctx.get("doctor", "医生"),
                          slot=ctx.get("slot", "周末"), greeting=ctx.get("greeting", "您好～"),
                          season_topic=ctx.get("season_topic", "有新活动"))

        result = qc.screen(text)
        self.qc_screened += 1
        if result.blocked:  # 不可能发生（模板受控），防御性兜底
            self.escalate(ts, lead_id, "模板触发合规拦截", {"verdict": result.verdict}, level="P0")
            return ""
        if send:
            self.log_action(ts, lead_id, "message_out", {"text": text, "scenario": scenario,
                                                         "qc": result.verdict})
        return text
