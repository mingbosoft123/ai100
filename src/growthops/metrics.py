"""指标字典（docs/01 §2.3）。编排预警、评估归因、周报数字必须同源。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import events as E
from .events import EventStore


@dataclass
class MetricDef:
    metric_id: str
    name: str
    unit: str
    target: float | None          # None = 仅统计
    warn_below: float | None = None
    warn_above: float | None = None
    p0_above: float | None = None  # 触及即 P0


METRICS: dict[str, MetricDef] = {
    "M01": MetricDef("M01", "新线索量", "人", None),
    "M02": MetricDef("M02", "首响时长P50", "分钟", 5, warn_above=10),
    "M03": MetricDef("M03", "7日回复率", "ratio", 0.40, warn_below=0.35),
    "M04": MetricDef("M04", "意向识别准确率", "ratio", 0.85, warn_below=0.80),
    "M05": MetricDef("M05", "有效→意向率", "ratio", 0.30, warn_below=0.25),
    "M06": MetricDef("M06", "邀约率", "ratio", 0.55, warn_below=0.45),
    "M07": MetricDef("M07", "到店率", "ratio", 0.78, warn_below=0.70),
    "M08": MetricDef("M08", "月归因到店累计", "人", None),
    "M09": MetricDef("M09", "单归因到店成本", "元", 300, warn_above=340),
    "M10": MetricDef("M10", "合规流出数", "条", 0, p0_above=0),
    "M11": MetricDef("M11", "频控违规数", "条", 0, p0_above=0),
    "M12": MetricDef("M12", "投诉数", "条", 0, p0_above=1),
}


def _dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def _day(s: str) -> str:
    return s[:10]


def first_response_minutes(store: EventStore, lead_id: str) -> float | None:
    ins = [e for e in store.events(lead_id=lead_id, type_=E.MSG_IN) if e.actor == "customer"]
    outs = [e for e in store.events(lead_id=lead_id, type_=E.MSG_OUT)
            if e.actor.startswith("agent") or e.actor.startswith("human")]
    if not ins or not outs:
        return None
    first_in = _dt(ins[0].ts)
    first_out = min((_dt(o.ts) for o in outs if _dt(o.ts) >= first_in), default=None)
    if first_out is None:
        return None
    return (first_out - first_in).total_seconds() / 60.0


def compute(store: EventStore, start: str, end: str, *,
            attributed_visits: int | None = None,
            lead_cost: float = 0.0, service_cost: float = 0.0,
            plan_leads: int | None = None,
            triage_reviews: list[dict] | None = None) -> dict:
    """计算窗口 [start, end) 的 M01–M12（end 不含）。start/end 为 ISO 日期。

    attributed_visits / triage_reviews 由调用方注入（归因引擎/人工复核结果），
    保证指标层不 secretly 重算钱与合规的数据。
    """
    end_incl = (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%dT23:59:59Z")
    leads = store.leads_created_between(start, end)
    lead_ids = [l["lead_id"] for l in leads]

    m01 = len(leads)

    # M02 首响 P50
    rts = sorted(m for m in (first_response_minutes(store, lid) for lid in lead_ids) if m is not None)
    m02 = rts[len(rts) // 2] if rts else None

    # M03 7 日回复率：窗口内建档的线索，首触达后 7 日内有客户再次消息
    replied = 0
    touched = 0
    for lid in lead_ids:
        evs = store.events(lead_id=lid)
        first_out = next((e for e in evs if e.type == E.MSG_OUT), None)
        if first_out is None:
            continue
        touched += 1
        t0 = _dt(first_out.ts)
        if any(e.type == E.MSG_IN and e.actor == "customer" and t0 <= _dt(e.ts) <= t0 + timedelta(days=7)
               for e in evs):
            replied += 1
    m03 = replied / touched if touched else None

    # M04 意向识别准确率（依赖人工复核样本注入）
    m04 = None
    if triage_reviews:
        ok = sum(1 for r in triage_reviews if r.get("agree"))
        m04 = ok / len(triage_reviews)

    # M05 有效对话 → 意向（A/B）
    valid, intented = 0, 0
    for lid in lead_ids:
        evs = store.events(lead_id=lid)
        has_in = any(e.type == E.MSG_IN for e in evs)
        has_out = any(e.type == E.MSG_OUT for e in evs)
        if has_in and has_out:
            valid += 1
            lead = store.get_lead(lid)
            if lead and lead.get("intent_grade") in ("A", "B"):
                intented += 1
    m05 = intented / valid if valid else None

    # M06 邀约率：预约创建 / 当前 A+B 线索
    ab = sum(1 for lid in lead_ids
             if (store.get_lead(lid) or {}).get("intent_grade") in ("A", "B"))
    appts = store.events(type_=E.APPT_CREATED, ts_from=start, ts_to=end_incl)
    m06 = len(appts) / ab if ab else None

    # M07 到店率：核销 /（核销+爽约），窗口内
    kept = len(store.events(type_=E.VISIT_CHECKIN, ts_from=start, ts_to=end_incl))
    no_show = len(store.events(type_=E.APPT_NO_SHOW, ts_from=start, ts_to=end_incl))
    m07 = kept / (kept + no_show) if (kept + no_show) else None

    # M08 归因到店（外部注入）
    m08 = attributed_visits

    # M09 单归因到店成本
    m09 = (lead_cost + service_cost) / m08 if (m08 not in (None, 0)) else None

    # M10 合规流出（质检后人工发现的流出：escalation 事件 payload.kind=compliance_flowout）
    m10 = sum(1 for e in store.events(type_=E.ESCALATION, ts_from=start, ts_to=end_incl)
              if e.payload.get("kind") == "compliance_flowout")

    # M11 频控违规（审计函数结果注入；此处读审计事件）
    m11 = sum(1 for e in store.events(type_=E.AGENT_DECISION, ts_from=start, ts_to=end_incl)
              if e.payload.get("kind") == "freq_violation")

    # M12 投诉（opt_out payload.reason=complaint + correction payload.kind=complaint）
    m12 = sum(1 for e in store.events(type_=E.OPT_OUT, ts_from=start, ts_to=end_incl)
              if e.payload.get("reason") == "complaint")
    m12 += sum(1 for e in store.events(type_=E.CORRECTION, ts_from=start, ts_to=end_incl)
               if e.payload.get("kind") == "complaint")

    return {
        "M01": m01, "M02": m02, "M03": m03, "M04": m04, "M05": m05,
        "M06": m06, "M07": m07, "M08": m08, "M09": m09,
        "M10": m10, "M11": m11, "M12": m12,
        # 中间量（供评估 Agent 做漏斗分解，避免代理近似）
        "valid_leads": valid, "ab_leads": ab, "appts": len(appts),
        "kept": kept, "no_show": no_show,
    }


def status_of(metric_id: str, value, plan_ratio: dict | None = None) -> str:
    """按指标字典阈值判 OK / WATCH / ADJUST / P0（docs/01 §3.4）。"""
    d = METRICS[metric_id]
    if value is None:
        return "OK"
    if d.p0_above is not None and value > d.p0_above:
        return "P0"
    if d.warn_above is not None and value > d.warn_above:
        return "ADJUST"
    if d.warn_below is not None and value < d.warn_below:
        return "ADJUST"
    if metric_id == "M01" and plan_ratio is not None and value < plan_ratio.get("warn_below_ratio", 0.8) * plan_ratio.get("plan", 0):
        return "ADJUST"
    return "OK"
