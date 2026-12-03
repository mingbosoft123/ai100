"""演示数据生成器：确定性随机（seed=42），覆盖归因边界案例 B1–B18 的可复现场景。

生成约 10 周合成事件，含：
- 正常漏斗（抖音/美团/微信/老客激活 多渠道）
- E1 服务期前预约、E3 员工到店、E4 人为导入、E5 30 日内重复到店、E6 opt_out 后到店
- B6 疑似无效到店、B16 AI 触达→人工接手成交、B18 仅领到店礼
- 一次"排班未同步导致周六爽约集中"的数据问题（供评估 Agent 下钻演示）
"""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta

from . import events as E
from .events import EventStore

CHANNELS = {
    "抖音私信": dict(eff=0.60, intent=0.26, invite=0.52, visit=0.76, volume=90),
    "美团": dict(eff=0.68, intent=0.30, invite=0.55, visit=0.80, volume=70),
    "微信私域": dict(eff=0.75, intent=0.38, invite=0.62, visit=0.84, volume=40),
    "老客激活": dict(eff=0.85, intent=0.50, invite=0.66, visit=0.86, volume=15),
}
PROJECTS = ["光子嫩肤", "水光针", "热玛吉", "洁牙", "祛斑"]

CONSULT_TEXTS = [
    "你们热玛吉做几次有效果？想约这周末看看",
    "水光针多少钱？别家做活动699",
    "热玛吉会不会很痛啊？会有副作用吗",
    "帮我闺蜜问下祛斑多少钱",
    "洗牙怎么预约？明天上午方便吗",
    "光子嫩肤做完会不会反弹啊，有点担心",
    "你们这个超声炮是正版仪器吗",
]


def _person(seed: str) -> str:
    return "0x" + hashlib.sha256(seed.encode()).hexdigest()[:6].upper()


def seed(store: EventStore, *, weeks: int = 10, start_date: str = "2026-09-21") -> dict:
    rng = random.Random(42)
    d0 = datetime.strptime(start_date, "%Y-%m-%d")
    service_start = (d0 + timedelta(days=14)).strftime("%Y-%m-%d")   # 前 2 周为服务期前
    lead_n = 0
    stats = {"leads": 0, "appts": 0, "visits": 0, "no_shows": 0, "deals": 0}
    samples = []   # 末周 inbound 样本，供 Agent 实跑（周报"Agent 做了什么"）

    def new_lead(day: datetime, channel: str) -> str:
        nonlocal lead_n
        lead_n += 1
        lid = f"L-{lead_n:04d}"
        store.upsert_lead(lid, _person(f"138{lead_n:08d}"), channel,
                          created_at=day.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          first_touch_at=day.strftime("%Y-%m-%dT%H:%M:%SZ"))
        return lid

    def ts(day: datetime, h: int | None = None, m: int = 0) -> str:
        if h is None:
            return day.strftime("%Y-%m-%dT%H:%M:%SZ")
        return day.replace(hour=h, minute=m, second=0).strftime("%Y-%m-%dT%H:%M:%SZ")

    for w in range(weeks):
        for cname, p in CHANNELS.items():
            for _ in range(p["volume"] // weeks):
                day = d0 + timedelta(days=w * 7 + rng.randint(0, 6),
                                     hours=rng.randint(9, 20), minutes=rng.randint(0, 59))
                lid = new_lead(day, cname)
                stats["leads"] += 1
                text = rng.choice(CONSULT_TEXTS)
                store.append(E.Event(lid, ts(day), E.MSG_IN, "customer", {"text": text}))
                if w >= weeks - 1:
                    samples.append((lid, text, ts(day)))
                first_out = day + timedelta(minutes=1)
                store.append(E.Event(lid, first_out.strftime("%Y-%m-%dT%H:%M:%SZ"), E.MSG_OUT,
                                     "agent:followup:v1", {"text": "首响"}))
                if rng.random() < p["eff"]:
                    store.append(E.Event(lid, ts(day + timedelta(hours=1)), E.MSG_IN,
                                         "customer", {"text": "继续聊"}))
                    grade = "A" if rng.random() < p["intent"] else "B"
                    store.set_intent_grade(lid, grade)
                    if rng.random() < p["invite"]:
                        appt_day = day + timedelta(days=rng.randint(2, 9))
                        store.append(E.Event(lid, ts(day + timedelta(hours=2)), E.APPT_CREATED,
                                             "agent:invitation:v1",
                                             {"project": rng.choice(PROJECTS), "doctor": "王医生"}))
                        stats["appts"] += 1
                        if rng.random() < p["visit"]:
                            store.append(E.Event(lid, ts(appt_day, 10, 30), E.VISIT_CHECKIN,
                                                 "clinic_system", {"checkin": True}))
                            stats["visits"] += 1
                            if rng.random() < 0.62:
                                amt = rng.choice([680, 980, 1680, 2980, 6800])
                                store.append(E.Event(lid, ts(appt_day, 11, 30), E.DEAL,
                                                     "clinic_system", {"amount": amt}))
                                stats["deals"] += 1
                        elif rng.random() < 0.5:
                            # 面诊后 7 日内二次预约（通过观察期，非疑似无效）
                            store.append(E.Event(lid, ts(appt_day + timedelta(days=3), 15),
                                                 E.APPT_CREATED, "agent:invitation:v1",
                                                 {"note": "面诊后复诊预约"}))
                        else:
                            store.append(E.Event(lid, ts(appt_day, 10, 0), E.APPT_NO_SHOW,
                                                 "clinic_system", {}))
                            stats["no_shows"] += 1

    # ---- 边界案例固定场景 ----
    base = d0 + timedelta(days=21)

    def mk(lid, person, channel, created, tags=None):
        store.upsert_lead(lid, person, channel, created_at=created, tags=tags)

    # E1：服务期前创建预约并到店（预约在服务起始日 d0+14 之前）
    mk("L-E001", _person("e1"), "美团", (d0 + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-E001", ts(d0 + timedelta(days=11), 10), E.APPT_CREATED,
                         "agent:invitation:v1", {"note": "服务期前创建"}))
    store.append(E.Event("L-E001", ts(base, 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-E001", ts(base, 11), E.DEAL, "clinic_system", {"amount": 980}))

    # E3：员工到店
    mk("L-E003", _person("e3"), "微信私域", base.strftime("%Y-%m-%dT%H:%M:%SZ"), tags=["staff"])
    store.append(E.Event("L-E003", ts(base, 10), E.MSG_OUT, "agent:reactivation:v1", {"text": "激活"}))
    store.append(E.Event("L-E003", ts(base + timedelta(days=1), 10), E.VISIT_CHECKIN, "clinic_system", {}))

    # E4：人为导入绕过系统（无任何触达链）
    mk("L-E004", _person("e4"), "线下收单", (base + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
       tags=["imported_manually"])
    store.append(E.Event("L-E004", ts(base + timedelta(days=3), 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-E004", ts(base + timedelta(days=3), 11), E.DEAL, "clinic_system", {"amount": 2980}))

    # E5：同一自然人 30 日内两次到店（第一次归因、第二次排除）
    mk("L-E501", _person("e5"), "微信私域", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-E501", ts(base, 9), E.MSG_OUT, "agent:followup:v1", {"text": "跟进"}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=1), 10), E.APPT_CREATED, "agent:invitation:v1", {}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=2), 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=2), 11), E.DEAL, "clinic_system", {"amount": 980}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=10), 9), E.MSG_OUT, "agent:reactivation:v1", {}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=12), 10), E.APPT_CREATED, "agent:invitation:v1", {}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=13), 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-E501", ts(base + timedelta(days=13), 11), E.DEAL, "clinic_system", {"amount": 680}))

    # E6：opt_out 后到店
    mk("L-E601", _person("e6"), "抖音私信", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-E601", ts(base, 9), E.MSG_OUT, "agent:followup:v1", {"text": "跟进"}))
    store.append(E.Event("L-E601", ts(base + timedelta(days=1), 9), E.OPT_OUT, "customer",
                         {"reason": "refusal"}))
    store.append(E.Event("L-E601", ts(base + timedelta(days=3), 10), E.VISIT_CHECKIN, "clinic_system", {}))

    # B6：到店后 7 天无消费无面诊无二约 → 疑似无效（观察期满）
    mk("L-B601", _person("b6"), "美团", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-B601", ts(base, 9), E.MSG_OUT, "agent:followup:v1", {"text": "跟进"}))
    store.append(E.Event("L-B601", ts(base + timedelta(days=1), 10), E.APPT_CREATED, "agent:invitation:v1", {}))
    store.append(E.Event("L-B601", ts(base + timedelta(days=2), 10), E.VISIT_CHECKIN, "clinic_system", {}))

    # B16：AI 触达 → 咨询师人工接手成交 → 仍计 AI 归因
    mk("L-B161", _person("b16"), "抖音私信", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-B161", ts(base, 9), E.MSG_IN, "customer", {"text": "咨询"}))
    store.append(E.Event("L-B161", ts(base, 9, 1), E.MSG_OUT, "agent:followup:v1", {"text": "建联"}))
    store.append(E.Event("L-B161", ts(base + timedelta(days=1), 10), E.APPT_CREATED, "human:consultant", {}))
    store.append(E.Event("L-B161", ts(base + timedelta(days=2), 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-B161", ts(base + timedelta(days=2), 12), E.DEAL, "clinic_system", {"amount": 6800}))

    # B18：仅领到店礼，无消费无面诊（观察期后判排除）——同 B6 规则
    mk("L-B181", _person("b18"), "美团", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-B181", ts(base, 9), E.MSG_OUT, "agent:followup:v1", {"text": "领取到店礼"}))
    store.append(E.Event("L-B181", ts(base + timedelta(days=1), 10), E.APPT_CREATED, "agent:invitation:v1", {}))
    store.append(E.Event("L-B181", ts(base + timedelta(days=2), 10), E.VISIT_CHECKIN, "clinic_system",
                         {"gift_only": True}))

    # B15：咨询师私联绕开系统（E4 变体：有建档，无触达链，人工核销）
    mk("L-B151", _person("b15"), "线下", (base + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.append(E.Event("L-B151", ts(base + timedelta(days=3), 10), E.VISIT_CHECKIN, "clinic_system", {}))
    store.append(E.Event("L-B151", ts(base + timedelta(days=3), 11), E.DEAL, "clinic_system", {"amount": 1680}))

    # 数据问题场景：排班未同步，某周六 4 单爽约集中（供评估下钻演示）
    # 找一个周六
    sat = d0 + timedelta(days=27)
    while sat.weekday() != 5:
        sat += timedelta(days=1)
    for i in range(4):
        lid = f"L-NS{i:02d}"
        mk(lid, _person(f"ns{i}"), "美团", (sat - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        store.append(E.Event(lid, ts(sat - timedelta(days=4), 9), E.MSG_OUT, "agent:followup:v1", {}))
        store.append(E.Event(lid, ts(sat - timedelta(days=2), 10), E.APPT_CREATED,
                             "agent:invitation:v1", {"doctor": "张医生", "note": "排班未同步停诊"}))
        store.append(E.Event(lid, ts(sat, 14), E.APPT_NO_SHOW, "clinic_system",
                             {"note": "张医生停诊未同步"}))
        stats["no_shows"] += 1

    # 内容/激活动作样本（供周报"Agent 做了什么"）
    for i in range(3):
        lid = f"L-QC{i:02d}"
        mk(lid, _person(f"qc{i}"), "抖音私信", base.strftime("%Y-%m-%dT%H:%M:%SZ"))
        store.append(E.Event(lid, ts(base, 12), E.ESCALATION, "agent:qc:v1",
                             {"kind": "qc_intercept", "category": "效果承诺"}))
    for i in range(2):
        lid = f"L-RS{i:02d}"
        mk(lid, _person(f"rs{i}"), "微信私域", (base - timedelta(days=100)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        store.append(E.Event(lid, ts(base, 15), E.MSG_OUT, "agent:reactivation:v1",
                             {"text": "沉睡唤醒", "campaign": "dormant-12"}))
        store.append(E.Event(lid, ts(base + timedelta(days=1), 15), E.MSG_IN, "customer", {"text": "怎么约"}))

    # ---- Agent 实跑：末周样本走 分诊→跟进 全链路（产生 agent_decision/agent_action/escalation） ----
    from .agents.followup import FollowupAgent
    from .agents.triage import TriageAgent
    ta, fa = TriageAgent(store), FollowupAgent(store)
    n_agent = 0
    for lid, text, t in samples[:12]:
        r = ta.triage(text, t, lid)
        if r.grade in ("A", "B") and not r.escalate:
            scenario = "价格异议" if "多少钱" in text or "699" in text else \
                       "风险顾虑" if "副作用" in text or "担心" in text else "默认"
            fa.reply(t, lid, scenario, customer_text=text,
                     ctx={"project": r.project}, send=True)
            n_agent += 1
    stats["agent_runs"] = n_agent

    stats["service_start"] = service_start
    stats["service_end"] = (d0 + timedelta(days=weeks * 7)).strftime("%Y-%m-%d")
    return stats
