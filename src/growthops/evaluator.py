"""评估 Agent（docs/01 §4）：连环替代归因 + 证据三件套 + pace + 周报。

独立性：只读事件表（T-1 快照语义），每条结论必须三件套齐全，缺一拒绝写入。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import attribution, metrics
from .events import EventStore


# ---------- 连环替代法（因子顺序固定，保证周间可比） ----------
def chain_replacement(factors: list[tuple[str, float, float]],
                      expr) -> dict:
    """factors: [(名称, 旧值, 新值)]，按给定顺序依次替换。
    expr: fn(**{名称: 值}) -> 到店数（目标函数）。
    返回 {因子: 影响量} 与校验。"""
    names = [n for n, _, _ in factors]
    old = {n: o for n, o, _ in factors}
    new = {n: v for n, _, v in factors}
    base = expr(**old)
    impacts, cur = {}, dict(old)
    for n in names:
        stepped = dict(cur)
        stepped[n] = new[n]
        impacts[n] = expr(**stepped) - expr(**cur)
        cur = stepped
    total = expr(**new) - base
    return {"base": base, "new": expr(**new), "impacts": impacts,
            "total": total, "check": round(sum(impacts.values()) - total, 9)}


def week_funnel_expr(include_dormant: bool = True):
    """月/周到店漏斗表达式（docs/01 §3.2.1）。

    因子顺序固定：线索量→有效率→意向率→(沉睡池→唤醒率)→邀约率→到店率
    """

    def expr(leads=0, eff=0.0, intent=0.0, dormant=0, wake=0.0, invite=0.0, visit=0.0):
        core = leads * eff * intent
        if include_dormant:
            core += dormant * wake
        return core * invite * visit

    return expr


FUNNEL_FACTOR_ORDER = ["leads", "eff", "intent", "dormant", "wake", "invite", "visit"]


# ---------- 证据三件套 ----------
@dataclass
class Conclusion:
    factor: str                    # 拖后腿的漏斗因子
    impact: float                  # 连环替代影响量
    category: str                  # 数据问题 / 执行问题 / 策略问题 / 外部因素(疑似)
    root_cause: str
    evidence_metric_group: str     # 分组对比（如 "M07 groupby=weekday"）
    evidence_samples: list[str]    # ≥3 个 lead_id
    severity: str = "P2"

    def validate(self) -> None:
        if not self.evidence_metric_group:
            raise ValueError("结论缺少分组对比证据（三件套 #2），拒绝写入")
        if len(self.evidence_samples) < 3:
            raise ValueError(f"结论样本证据不足 3 条（当前 {len(self.evidence_samples)}），拒绝写入")
        if self.category == "外部因素":
            self.severity = "P2"     # 外部因素只能列'疑似'，人工确认后才能作免责依据
        if self.category not in ("数据问题", "执行问题", "策略问题", "外部因素(疑似)"):
            raise ValueError(f"未知原因类别 {self.category!r}")


# ---------- pace ----------
def weekday_weights(store: EventStore, history_days: int = 90) -> list[float]:
    """按历史到店的星期分布生成日权重（7 个，周一..周日），无历史则均匀。"""
    since = (datetime.utcnow() - timedelta(days=history_days)).strftime("%Y-%m-%dT00:00:00Z")
    visits = store.events(type_="visit_checkin", ts_from=since)
    counts = [0] * 7
    for v in visits:
        counts[datetime.strptime(v.ts, "%Y-%m-%dT%H:%M:%SZ").weekday()] += 1
    s = sum(counts)
    return [c / s for c in counts] if s else [1 / 7] * 7


def pace(store: EventStore, month: str, target: int, today: str,
         actual: int | None = None) -> dict:
    """月 pace：expected = 目标 ×（已过天数权重 / 全月权重）。
    actual 默认统计核销数；传入归因口径的到店数时以此为准（M08 与目标同口径）。"""
    weights = weekday_weights(store)
    y, m = int(month[:4]), int(month[5:7])
    d0 = datetime(y, m, 1)
    days_in_month = (datetime(y + (m == 12), (m % 12) + 1, 1) - d0).days
    today_dt = datetime.strptime(today, "%Y-%m-%d")
    elapsed = max(0, (today_dt - d0).days)          # 已完整过去的天数
    n = min(elapsed, days_in_month)
    w_elapsed = sum(weights[(d0 + timedelta(days=i)).weekday()] for i in range(n))
    w_month = sum(weights[(d0 + timedelta(days=i)).weekday()] for i in range(days_in_month))
    expected = round(target * w_elapsed / w_month, 1) if w_month else 0.0
    if actual is None:
        start = month + "-01T00:00:00Z"
        end = (d0 + timedelta(days=n)).strftime("%Y-%m-%dT00:00:00Z")
        actual = len(store.events(type_="visit_checkin", ts_from=start, ts_to=end))
    return {"month": month, "target": target, "expected_mtd": expected,
            "actual_mtd": actual, "gap": round(actual - expected, 1),
            "status": "behind" if actual - expected < -3 else "on_track"}


# ---------- 周评估 ----------
def weekly_evaluation(store: EventStore, this_week: tuple[str, str],
                      prev_week: tuple[str, str], *, month: str, target: int,
                      today: str, service_start: str, service_end: str,
                      cost_this: float = 0.0, cost_cap: float = 300.0,
                      conclusions: list[Conclusion] | None = None,
                      config: dict | None = None) -> dict:
    """两周漏斗对比 → 连环替代 → 结论（三件套校验）→ 周报数据。
    归因口径在本函数内部统一调用归因引擎（M08 与目标同口径）。"""
    verdicts = attribution.evaluate_month(store, month, service_start=service_start,
                                          service_end=service_end, now=today, config=config)
    attributed = [v for v in verdicts if v.verdict == attribution.ATTRIBUTED]
    attributed_this = sum(1 for v in attributed if this_week[0] <= v.visit_ts[:10] < this_week[1])
    attributed_prev = sum(1 for v in attributed if prev_week[0] <= v.visit_ts[:10] < prev_week[1])
    attributed_mtd = sum(1 for v in attributed if v.visit_ts[:10] < today)

    def funnel_of(window: tuple[str, str], attributed: int) -> dict:
        mv = metrics.compute(store, window[0], window[1], attributed_visits=attributed)
        leads = mv["M01"] or 0
        valid = mv.get("valid_leads") or 0
        ab = mv.get("ab_leads") or 0
        appts = mv.get("appts") or 0
        kept, no_show = mv.get("kept") or 0, mv.get("no_show") or 0
        # 真实漏斗因子（非代理）：有效率=有效对话/线索，意向=A·B/有效，邀约=预约/A·B，到店=核销/预约
        eff = valid / leads if leads else 0.0
        intent = ab / valid if valid else 0.0
        invite = appts / ab if ab else 0.0
        visit = kept / (kept + no_show) if (kept + no_show) else 0.0
        return {"leads": leads, "eff": round(eff, 4), "intent": round(intent, 4),
                "invite": round(invite, 4), "visit": round(visit, 4), "M": mv}

    cur = funnel_of(this_week, attributed_this)
    prev = funnel_of(prev_week, attributed_prev)
    factors = [(k, prev[k], cur[k]) for k in ("leads", "eff", "intent", "invite", "visit")]
    decomp = chain_replacement(factors, week_funnel_expr(include_dormant=False))

    for c in (conclusions or []):
        c.validate()

    p = pace(store, month, target, today, actual=attributed_mtd)
    m = cur["M"]
    if cost_this == 0:
        m["M09"] = None       # 无成本输入时不显示误导性的 0 元
    return {
        "week": this_week, "prev": prev, "cur": cur, "decomposition": decomp,
        "pace": p, "metrics": m,
        "attributed_week": attributed_this, "attributed_prev_week": attributed_prev,
        "cost": {"per_visit": round(cost_this / attributed_this, 1) if attributed_this else None,
                 "cap": cost_cap},
        "conclusions": [c.__dict__ for c in (conclusions or [])],
    }


def render_weekly_report(r: dict, agent_actions: list[str], escalations: list[str],
                         decisions: list[str]) -> str:
    """docs/01 §4.6 周报模板。"""
    m = r["metrics"]
    p = r["pace"]
    decomp = r["decomposition"]
    top = sorted(decomp["impacts"].items(), key=lambda kv: kv[1])[:3]

    lines = [
        "# AI 增长部门周报",
        "",
        "## 一句话结论",
        f"本周 AI 归因到店 {r.get('attributed_week', '-')} 人（上周 {r.get('attributed_prev_week', '-')}）；"
        f"月累计 {p['actual_mtd']} 人，pace 预期 {p['expected_mtd']}，"
        f"{'落后' if p['gap'] < 0 else '领先'} {abs(p['gap'])} 人；"
        + ("主因：" + "；".join(f"{n} 贡献 {v:+.2f}" for n, v in top[:1]) + "。" if top else "各因子平稳。"),
        "",
        "## 目标进度",
        "| 指标 | 本期 | 目标 | 状态 |",
        "|---|---|---|---|",
        f"| 归因到店(M08) | {p['actual_mtd']} | {p['target']} | {'⚠️' if p['gap'] < -3 else '✅'} |",
        f"| 邀约率(M06) | {_pct(m['M06'])} | ≥55% | {_flag(m['M06'], 0.55, 'below')} |",
        f"| 到店率(M07) | {_pct(m['M07'])} | ≥78% | {_flag(m['M07'], 0.78, 'below')} |",
        f"| 7日回复率(M03) | {_pct(m['M03'])} | ≥40% | {_flag(m['M03'], 0.40, 'below')} |",
        f"| 单归因到店成本(M09) | {m['M09'] or '-'} 元 | ≤{r['cost']['cap']} | "
        f"{_flag(m['M09'], r['cost']['cap'], 'above')} |",
        f"| 合规流出(M10) / 投诉(M12) | {m['M10']} / {m['M12']} | 0 | "
        f"{'❌' if (m['M10'] or m['M12']) else '✅'} |",
        "",
        "## 拖后腿环节（连环替代，因子顺序固定）",
    ]
    for name, impact in decomp["impacts"].items():
        cn = {"leads": "线索量", "eff": "有效率", "intent": "意向率",
              "invite": "邀约率", "visit": "到店率"}[name]
        lines.append(f"- {cn}: {impact:+.2f} 到店")
    lines += ["", "## Agent 本周自动做了什么"]
    lines += [f"- {a}" for a in agent_actions] or ["- （无）"]
    lines += ["", "## 需要您决策"]
    lines += [f"- {d}" for d in decisions] or ["- 无"]
    if escalations:
        lines += ["", "## 异常与升级"]
        lines += [f"- {e}" for e in escalations]
    lines += ["", "## 下周计划", "- 按目标树推进未完成杠杆；实验结论回写评估集。"]
    return "\n".join(lines)


def _pct(x):
    return f"{x * 100:.0f}%" if isinstance(x, (int, float)) else "-"


def _flag(v, threshold, direction):
    if v is None:
        return "-"
    ok = v >= threshold if direction == "below" else v <= threshold
    return "✅" if ok else "❌"
