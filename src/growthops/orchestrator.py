"""编排 Agent（docs/01 §3，Phase 1 规则版）：巡检 + 路由 + 决策表 + 升级。

Phase 1 形态（docs/01 §7）：无 LLM 的规则调度器；07:00 巡检 M01–M12 → 动作。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import metrics
from .events import EventStore
from .metrics import status_of


@dataclass
class RouteRule:
    condition: str
    route: str
    model_tier: str
    sla: str


ROUTES: list[RouteRule] = [
    RouteRule("新线索·A类", "跟进 Agent 实时会话", "大模型", "首响<60秒"),
    RouteRule("新线索·B类", "跟进 Agent 队列", "大模型", "首响<10分钟"),
    RouteRule("新线索·C类", "跟进 Agent 批量跟进", "小模型", "2小时内，3天×2次"),
    RouteRule("D/无效/明确拒绝", "不触达，打标归档", "—", "—"),
    RouteRule("分诊置信度<0.7", "人工池（咨询师）", "—", "30分钟内提示"),
    RouteRule("A类客户明确要求人工", "咨询师接管", "—", "立即"),
    RouteRule("爽约客户", "邀约 Agent 二次邀约", "大模型", "爽约后2小时内"),
    RouteRule("沉睡客户(术后3/6/12月)", "激活 Agent", "小模型(文案)/大模型(回复后)", "批量，日间时段"),
]


def route_lead(grade: str, confidence: float, *, requires_human: bool = False,
               no_show: bool = False, dormant: bool = False) -> RouteRule:
    if no_show:
        return next(r for r in ROUTES if r.condition == "爽约客户")
    if dormant:
        return next(r for r in ROUTES if r.condition.startswith("沉睡客户"))
    if requires_human or confidence < 0.7:
        return next(r for r in ROUTES if "人工池" in r.condition)
    if grade == "A":
        return ROUTES[0]
    if grade == "B":
        return ROUTES[1]
    if grade in ("C", "D", "invalid"):
        return ROUTES[3] if grade in ("D", "invalid") else ROUTES[2]
    return ROUTES[2]


@dataclass
class Finding:
    metric_id: str
    value: object
    status: str
    auto_action: str = ""
    human_action: str = ""


# 决策表（docs/01 §3.5）
DECISION_TABLE: dict[str, tuple[str, str]] = {
    "M03": ("启动话术 B 版 A/B 实验（AB-xxx）", "复核钩子活动是否到期"),
    "M06": ("更换钩子 A/B；调整邀约时段分布", "到店礼预算调整"),
    "M07": ("提醒加密（T-1天+前2h）", "排班同步问题转机构；到店礼兑现"),
    "M05": ("通知投放分析 Agent 出分渠道报告", "渠道预算调整"),
    "M01": ("通知内容 Agent 提频", "加投放预算（老板批）"),
    "M09": ("触发成本校验重算", "目标修订决策（方案A/B/C）"),
    "M04": ("分诊阈值收紧（更多转人工）", "标注回流任务（咨询师）"),
    "M11": ("冻结相关触达序列，人工复核", "频控合规复盘"),
    "M12": ("暂停相关话术版本，人工介入", "投诉处理与客户安抚"),
    "M10": ("立即回滚话术版本", "合规复盘（P0）"),
}


@dataclass
class DailyPlan:
    date: str
    findings: list[Finding] = field(default_factory=list)
    route_changes: list[dict] = field(default_factory=list)
    escalations: list[dict] = field(default_factory=list)
    status: str = "OK"


def daily_inspection(store: EventStore, date: str, *, metric_values: dict,
                     plan_leads: int | None = None) -> DailyPlan:
    """07:00 巡检（docs/01 §3.4）。metric_values 由指标层注入（T-1 日结）。
    P0（M10/M11/M12）触发立即动作。"""
    plan = DailyPlan(date=date)
    for mid in ("M01", "M02", "M03", "M04", "M05", "M06", "M07", "M09", "M10", "M11", "M12"):
        v = metric_values.get(mid)
        st = status_of(mid, v, plan_ratio={"plan": plan_leads} if plan_leads else None)
        f = Finding(mid, v, st)
        if st in ("ADJUST", "P0") and mid in DECISION_TABLE:
            f.auto_action, f.human_action = DECISION_TABLE[mid]
            plan.escalations.append({
                "level": "P0" if st == "P0" else "P1",
                "metric": mid, "value": v,
                "auto": f.auto_action, "human": f.human_action,
            })
        if st != "OK":
            plan.route_changes.append({"rule": f"{mid} 触发", "change": f.auto_action or "人工处理"})
        plan.findings.append(f)
    plan.status = "P0" if any(f_.status == "P0" for f_ in plan.findings) else \
                  "ADJUST" if any(f_.status == "ADJUST" for f_ in plan.findings) else "OK"
    return plan
