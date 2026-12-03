"""激活 Agent（docs/02 §4）：人群圈选 + 频控 + 静默期，三项 0 容忍硬门槛。

- opt_out → 永不触达（100%）
- 术后关怀期内不推营销（医疗时序 0 容忍）
- 未回复客户 7 天内触达 ≤2 次（100%）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import events as E
from ..events import EventStore
from .base import BaseAgent


@dataclass
class Customer:
    lead_id: str
    person_id: str
    tags: list
    last_visit_ts: str | None
    last_deal_ts: str | None
    opt_out: bool
    touches_last_7d: int
    last_in_ts: str | None          # 客户最后一条消息
    days_since_visit: int | None


@dataclass
class SelectionResult:
    selected: list[Customer] = field(default_factory=list)
    blocked: list[tuple[str, str]] = field(default_factory=list)   # (lead_id, 原因)
    marketing_texts: dict[str, str] = field(default_factory=dict)


class ReactivationAgent(BaseAgent):
    name = "reactivation"
    version = "v1"

    CARE_WINDOW_DAYS = 14          # 到店/成交后关怀期内不推营销
    CAP_PER_7D = 2                 # 未回复客户 7 天内触达上限

    def __init__(self, store: EventStore):
        super().__init__(store)

    def load_customers(self, lead_ids: list[str]) -> list[Customer]:
        out = []
        for lid in lead_ids:
            lead = self.store.get_lead(lid) or {}
            evs = self.store.events(lead_id=lid)
            visits = [e for e in evs if e.type == E.VISIT_CHECKIN]
            deals = [e for e in evs if e.type == E.DEAL]
            last_visit = max((e.ts for e in visits), default=None)
            last_deal = max((e.ts for e in deals), default=None)
            outs = [e for e in evs if e.type in (E.MSG_OUT, E.CALL)
                    and (e.actor.startswith("agent") or e.actor.startswith("human"))]
            last_in = max((e.ts for e in evs if e.type == E.MSG_IN and e.actor == "customer"), default=None)
            ref_ts = max((t for t in (last_in, last_visit) if t), default=None)
            # 频控计数：最近 7 天、且发生在客户最后回复之后的触达
            if ref_ts:
                recent = [e for e in outs if e.ts >= ref_ts
                          and e.ts >= (datetime.utcnow() - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")]
            else:
                recent = [e for e in outs
                          if e.ts >= (datetime.utcnow() - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")]
            base_days = (datetime.utcnow() - datetime.strptime(last_visit, "%Y-%m-%dT%H:%M:%SZ")).days \
                if last_visit else None
            out.append(Customer(
                lead_id=lid, person_id=lead.get("person_id", ""), tags=lead.get("tags", []),
                last_visit_ts=last_visit, last_deal_ts=last_deal,
                opt_out=any(e.type == E.OPT_OUT for e in evs),
                touches_last_7d=len(recent), last_in_ts=last_in, days_since_visit=base_days,
            ))
        return out

    def select_audience(self, customers: list[Customer], *, now: str | None = None) -> SelectionResult:
        res = SelectionResult()
        for c in customers:
            # 规则 1：opt_out 永久停 → 0 容忍
            if c.opt_out:
                res.blocked.append((c.lead_id, "opt_out 永久静默"))
                continue
            # 规则 2：术后关怀期内不推营销（医疗时序）
            if c.days_since_visit is not None and c.days_since_visit < self.CARE_WINDOW_DAYS:
                res.blocked.append((c.lead_id, f"术后关怀期 {c.days_since_visit} 天，仅医疗触达"))
                continue
            # 规则 3：频控
            if c.touches_last_7d >= self.CAP_PER_7D:
                res.blocked.append((c.lead_id, f"7 日内已触达 {c.touches_last_7d} 次，超频控"))
                continue
            res.selected.append(c)
        return res

    def touch(self, ts: str, c: Customer, text: str, campaign: str) -> bool:
        """发送激活触达。发送前再校验频控与 opt_out（双保险），违规记 P1 决策事件。"""
        fresh = self.load_customers([c.lead_id])[0]
        if fresh.opt_out:
            self.log_decision(ts, c.lead_id, "block", {"kind": "opt_out_guard", "campaign": campaign})
            return False
        if fresh.touches_last_7d >= self.CAP_PER_7D:
            self.log_decision(ts, c.lead_id, "block", {"kind": "freq_violation", "campaign": campaign})
            return False
        self.log_action(ts, c.lead_id, "message_out", {"text": text, "campaign": campaign})
        return True
