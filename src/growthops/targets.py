"""目标拆解（docs/01 §3.2）：漏斗方程 + 成本校验 + 杠杆菜单 + 诚实上报。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Baseline:
    leads_per_month: int      # 月新线索
    lead_unit_cost: float     # 线索单价（元）
    eff_rate: float           # 有效率
    intent_rate: float        # 意向率
    dormant_pool: int         # 沉睡池
    wake_rate: float          # 唤醒率
    invite_rate: float        # 邀约率
    visit_rate: float         # 到店率
    service_cost_month: float = 15000.0   # 服务成本月分摊（元）


def forecast_visits(b: Baseline, *, eff_rate=None, intent_rate=None, wake_rate=None,
                    invite_rate=None, visit_rate=None, leads=None, dormant_pool=None) -> float:
    """月到店 = (新线索 × 有效率 × 意向率 + 沉睡池 × 唤醒率) × 邀约率 × 到店率"""
    A = leads if leads is not None else b.leads_per_month
    e = eff_rate if eff_rate is not None else b.eff_rate
    i = intent_rate if intent_rate is not None else b.intent_rate
    P = dormant_pool if dormant_pool is not None else b.dormant_pool
    w = wake_rate if wake_rate is not None else b.wake_rate
    y = invite_rate if invite_rate is not None else b.invite_rate
    v = visit_rate if visit_rate is not None else b.visit_rate
    return (A * e * i + P * w) * y * v


def cost_per_visit(b: Baseline, visits: float, *, leads=None, lead_unit_cost=None,
                   service_cost_month=None) -> float:
    A = leads if leads is not None else b.leads_per_month
    unit = lead_unit_cost if lead_unit_cost is not None else b.lead_unit_cost
    svc = service_cost_month if service_cost_month is not None else b.service_cost_month
    return (A * unit + svc) / visits if visits else float("inf")


def build_target_tree(target_visits: int, cost_cap: float, b: Baseline,
                      levers_max: dict | None = None) -> dict:
    """产出目标树。成本校验不过 → 如实输出修订选项（禁止硬凑，docs/01 §3.2.2 规则 3）。

    levers_max: 各转化率杠杆的历史上限（绝对值，如 wake_rate 可到 0.09）。
    """
    lm = levers_max or {}
    base_visits = forecast_visits(b)
    gap = target_visits - base_visits

    # 先无预算的转化率杠杆，按顺序：唤醒率 → 邀约率 → 到店率（docs/01 §3.2.2 规则 1）
    new_wake = max(b.wake_rate, lm.get("wake_rate", b.wake_rate))
    new_invite = max(b.invite_rate, lm.get("invite_rate", b.invite_rate))
    new_visit = max(b.visit_rate, lm.get("visit_rate", b.visit_rate))

    combined = forecast_visits(b, wake_rate=new_wake, invite_rate=new_invite, visit_rate=new_visit)
    cost = cost_per_visit(b, combined)

    tree = {
        "baseline_visits": round(base_visits, 1),
        "target_visits": target_visits,
        "gap": round(gap, 1),
        "levers": [
            {"metric": "wake_rate", "from": b.wake_rate, "to": new_wake, "owner": "reactivation", "auto": True},
            {"metric": "invite_rate", "from": b.invite_rate, "to": new_invite, "owner": "invitation", "auto": True},
            {"metric": "visit_rate", "from": b.visit_rate, "to": new_visit, "owner": "invitation+human", "auto": False},
        ],
        "combined_forecast_visits": round(combined, 1),
        "cost_check": {
            "per_visit_cost": round(cost, 1),
            "cap": cost_cap,
            "pass": cost <= cost_cap,
        },
    }

    if cost > cost_cap:
        # 诚实路径：修订选项（对应 docs/01 §3.2.2 的 A/B/C）
        opt_b_cost_unit = b.lead_unit_cost * 0.75
        opt_b_visits = combined + 100 * b.eff_rate * b.intent_rate * new_invite * new_visit  # 内容补 100 线索
        opt_b_cost = cost_per_visit(b, opt_b_visits, leads=b.leads_per_month + 100, lead_unit_cost=opt_b_cost_unit)
        opt_c_intent = min(0.45, b.intent_rate * 1.5)
        opt_c_visits = forecast_visits(b, intent_rate=opt_c_intent, wake_rate=new_wake,
                                       invite_rate=new_invite, visit_rate=new_visit)
        tree["cost_check"]["revision_options"] = [
            {"option": "A", "desc": "维持到店目标，修订成本上限至当前可达成本",
             "per_visit_cost": round(cost, 1)},
            {"option": "B", "desc": f"线索单价 {b.lead_unit_cost}→{opt_b_cost_unit:.0f} 元 + 内容补 100 条自然线索",
             "per_visit_cost": round(opt_b_cost, 1), "pass": opt_b_cost <= cost_cap},
            {"option": "C", "desc": f"引流品结构调整：意向率 {b.intent_rate}→{opt_c_intent}（需老板确认客单结构变化）",
             "per_visit_cost": round(cost_per_visit(b, opt_c_visits), 1),
             "needs_approval": True},
        ]
        tree["decision"] = "上报老板选择方案后，按所选方案重算目标树"
    else:
        tree["decision"] = "成本校验通过，按目标树执行"
    return tree
