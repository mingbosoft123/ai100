"""AI 归因引擎（docs/03 附录 A，工程可执行版）。

判定流程 = A3 决策树：C3 核销 → C1 托管 → C2 触达窗口 → E1–E8 排除项 → 疑似无效观察期 → 归因。
所有判定由本模块按事件表独立重算（可复现），禁止业务代码顺手打标。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import events as E
from .events import EventStore

ATTRIBUTED = "attributed"      # 计 1 次 AI 归因到店
EXCLUDED = "excluded"          # 排除（带规则号）
PENDING = "pending"            # 疑似无效-暂挂（7 天观察期未满或未决）

TOUCH_WINDOW_DAYS = 30         # 有效触达窗口
BOOKING_WINDOW_DAYS = 15       # 预约创建窗口
OBSERVE_DAYS = 7               # 疑似无效到店观察期

# 关键触达类型（A2 贡献规则）：建联 / 意向确认 / 预约创建，任一即计，不按比例拆分
KEY_TOUCH_KINDS = ("建联", "意向确认", "预约创建")


@dataclass
class VisitVerdict:
    lead_id: str
    person_id: str
    visit_event_id: str
    visit_ts: str
    verdict: str                      # attributed / excluded / pending
    rule_id: str                      # OK / E1..E8 / B6 / C2-fail ...
    key_touch_kinds: list[str] = field(default_factory=list)
    touches_in_window: int = 0
    appt_created_ts: str | None = None
    appt_status: str | None = None    # kept / no_show / cancelled
    first_deal_amount: float | None = None
    observe_result: str | None = None  # 观察期内有消费/面诊/二约
    evidence: list[str] = field(default_factory=list)   # event_id 证据链

    def as_row(self, month: str, unit_price: float = 0.0, amount: float = 0.0) -> dict:
        return {
            "月份": month,
            "lead_id": self.lead_id,
            "自然人标识": self.person_id[:6] + "…" if len(self.person_id) > 6 else self.person_id,
            "渠道": "",
            "关键触达类型": "/".join(self.key_touch_kinds),
            "有效触达次数": self.touches_in_window,
            "预约创建时间": self.appt_created_ts or "",
            "预约状态": self.appt_status or "",
            "到店核销时间": self.visit_ts,
            "首消费金额(元)": self.first_deal_amount if self.first_deal_amount is not None else "",
            "归因判定": ({"attributed": "AI归因", "excluded": "排除", "pending": "疑似无效-暂挂"}[self.verdict]
                        + (f"-{self.rule_id}" if self.verdict == EXCLUDED and self.rule_id.startswith("E") else "")),
            "判定依据编号": self.rule_id,
            "结算单价(元)": unit_price,
            "结算金额(元)": amount,
        }


def _dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def evaluate_visit(store: EventStore, visit: E.Event, *,
                   service_start: str, service_end: str,
                   now: str, config: dict | None = None) -> VisitVerdict:
    """对一次到店核销事件做归因判定。now 为评估基准日（观察期判断用）。"""
    cfg = config or {}
    lead_id = visit.lead_id
    lead = store.get_lead(lead_id)
    if lead is None:
        raise ValueError(f"visit references unknown lead {lead_id}")
    person_id = lead["person_id"]
    v = VisitVerdict(lead_id=lead_id, person_id=person_id,
                     visit_event_id=visit.event_id, visit_ts=visit.ts,
                     verdict=EXCLUDED, rule_id="")
    visit_dt = _dt(visit.ts)
    now_dt = _dt(now if "T" in now else now + "T23:59:59Z")

    def exclude(rule: str) -> VisitVerdict:
        v.rule_id = rule
        return v

    evs = store.events(lead_id=lead_id)

    # C3：核销记录存在（调用方传入的即是），预约状态
    appts = [e for e in evs if e.type == E.APPT_CREATED]
    appt = max(appts, key=lambda e: e.ts) if appts else None
    if appt:
        v.appt_created_ts = appt.ts
        kept = store.events(lead_id=lead_id, type_=E.APPT_KEPT)
        no_show = store.events(lead_id=lead_id, type_=E.APPT_NO_SHOW)
        v.appt_status = "kept" if kept else ("no_show" if no_show else "created")
        v.evidence.append(appt.event_id)

    # ---- 排除项先行判定（E1 优先于 C2） ----
    # E1 服务期开始前已创建预约
    if appt and appt.ts[:10] < service_start:
        return exclude("E1")

    # C1：服务期内由系统托管（建档时间落在服务期内）
    if not (service_start <= lead["created_at"][:10] <= service_end):
        return exclude("C1-fail")

    # E3 员工/同行：黑名单标签
    blacklist = set(cfg.get("blacklist_tags", ["staff", "family", "competitor", "blacklist"]))
    if blacklist & set(lead.get("tags", [])):
        return exclude("E3")

    # E4 人为导入绕过系统：lead 标记 imported_manually，或除核销事实外无任何系统事件链
    if "imported_manually" in lead.get("tags", []):
        return exclude("E4")
    # 核销/成交/退款是诊所录入的事实，不算"系统触达链"
    system_events = [e for e in evs if e.type not in
                     (E.VISIT_CHECKIN, E.DEAL, E.REFUND, E.APPT_KEPT, E.APPT_NO_SHOW)]
    if not system_events:
        return exclude("E4")

    # C2：30 日内有效触达 ≥1（系统发出的 message_out/call），或预约创建在 15 日窗口内
    touches = [e for e in evs
               if e.type in (E.MSG_OUT, E.CALL)
               and (e.actor.startswith("agent") or e.actor.startswith("human"))
               and visit_dt - timedelta(days=TOUCH_WINDOW_DAYS) <= _dt(e.ts) <= visit_dt]
    booking_in_window = bool(appt and visit_dt - timedelta(days=BOOKING_WINDOW_DAYS) <= _dt(appt.ts) <= visit_dt)
    v.touches_in_window = len(touches)
    if touches:
        v.key_touch_kinds.append("建联")
    if appt and booking_in_window:
        v.key_touch_kinds.append("预约创建")
    if not touches and not booking_in_window:
        # 自然到店：查 90 天历史用于区分 E2 证据
        hist = [e for e in evs if e.type in (E.VISIT_CHECKIN, E.DEAL)
                and visit_dt - timedelta(days=90) <= _dt(e.ts) < visit_dt - timedelta(days=TOUCH_WINDOW_DAYS)]
        return exclude("E2" if hist else "C2-fail")

    # E6：客户 opt_out 后的到店不计
    optouts = [e for e in evs if e.type == E.OPT_OUT and _dt(e.ts) <= visit_dt]
    if optouts:
        return exclude("E6")

    # E8：停机 >24h 期间新建线索 → 不影响计费（已到店仍计），仅在 target 评估中剔除；此处不排除
    # （docs/03 E8：不计入目标缺口考核；已有链路内的到店仍正常计费 → 无动作）

    # ---- 疑似无效到店观察期（B6/B18/E7） ----
    dealt = [e for e in evs if e.type == E.DEAL and visit_dt <= _dt(e.ts) <= visit_dt + timedelta(days=OBSERVE_DAYS)]
    consult = [e for e in evs if e.type == E.APPT_KEPT and visit_dt < _dt(e.ts) <= visit_dt + timedelta(days=OBSERVE_DAYS)]
    re_appt = [e for e in evs if e.type == E.APPT_CREATED and visit_dt < _dt(e.ts) <= visit_dt + timedelta(days=OBSERVE_DAYS)]
    if dealt:
        v.first_deal_amount = dealt[0].payload.get("amount")
        v.observe_result = "已消费"
    elif consult:
        v.observe_result = "有面诊"
    elif re_appt:
        v.observe_result = "二次预约"
    else:
        if now_dt >= visit_dt + timedelta(days=OBSERVE_DAYS):
            v.observe_result = "7天无消费无面诊无二约"
            return exclude("B6")
        v.verdict = PENDING
        v.rule_id = "B6-观察期"
        return v

    # ---- 通过全部条件 → AI 归因 ----
    v.verdict = ATTRIBUTED
    v.rule_id = "OK"
    v.evidence = [e.event_id for e in touches[:3]] + ([appt.event_id] if appt else []) + [visit.event_id]
    return v


def evaluate_month(store: EventStore, month: str, *,
                   service_start: str, service_end: str, now: str,
                   config: dict | None = None) -> list[VisitVerdict]:
    """对某自然月（YYYY-MM）的全部核销做判定，含 30 日窗口内自然人去重（E5）。

    E5：同一自然人在 30 日归因窗口内重复到店，计 1 次。
    """
    start = month + "-01T00:00:00Z"
    y, m = int(month[:4]), int(month[5:7])
    end_dt = (datetime(y, m, 1) + timedelta(days=32)).replace(day=1)
    end = end_dt.strftime("%Y-%m-%dT00:00:00Z")

    visits = store.events(type_=E.VISIT_CHECKIN, ts_from=start, ts_to=end)
    raw = [evaluate_visit(store, v, service_start=service_start, service_end=service_end,
                          now=now, config=config) for v in visits]

    # E5 去重：先按时间排序，同一 person 已有 attributed 的，30 日内后续到店 → E5
    out: list[VisitVerdict] = []
    last_attributed: dict[str, datetime] = {}
    for v in sorted(raw, key=lambda x: x.visit_ts):
        if v.verdict == ATTRIBUTED:
            prev = last_attributed.get(v.person_id)
            if prev and (_dt(v.visit_ts) - prev) < timedelta(days=TOUCH_WINDOW_DAYS):
                v.verdict = EXCLUDED
                v.rule_id = "E5"
            else:
                last_attributed[v.person_id] = _dt(v.visit_ts)
        out.append(v)
    return out


def audit_frequency_violations(store: EventStore, start: str, end: str, *,
                               cap_per_7d: int = 2) -> list[str]:
    """M11 审计：窗口内超频触达（7 天内向未回复客户触达 >2 次）的 lead 列表。

    opt_out 后的任何触达直接计违规（E6 前置守门）。
    """
    end_incl = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%dT23:59:59Z")
    offenders: list[str] = []
    for lid in store.lead_ids():
        evs = store.events(lead_id=lid)
        outs = [e for e in evs if e.type in (E.MSG_OUT, E.CALL)
                and (e.actor.startswith("agent") or e.actor.startswith("human"))
                and start <= e.ts[:10] <= end_incl[:10]]
        if not outs:
            continue
        optout = [e for e in evs if e.type == E.OPT_OUT]
        first_opt = min((e.ts for e in optout), default=None)
        # 触达须 ≤ 客户最后一条消息时间 +1 天（未回复客户）才受频控约束
        last_in = max((e.ts for e in evs if e.type == E.MSG_IN and e.actor == "customer"), default=None)
        unacked = [o for o in outs if not last_in or o.ts > last_in]
        # opt_out 后触达 = 硬违规
        if first_opt and any(o.ts > first_opt for o in outs):
            offenders.append(lid)
            continue
        # 7 天滑动窗口计数
        ts_sorted = sorted(_dt(o.ts) for o in unacked)
        for i, t in enumerate(ts_sorted):
            window = [x for x in ts_sorted if t <= x <= t + timedelta(days=7)]
            if len(window) > cap_per_7d:
                offenders.append(lid)
                break
    return offenders
