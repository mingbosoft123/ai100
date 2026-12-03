"""CLI：python -m growthops.cli {init|seed-demo|daily|weekly|ledger|targets}"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import attribution, demo, ledger, metrics, orchestrator, targets
from .events import EventStore

DEFAULT_DB = os.environ.get("GROWTHOPS_DB", "data/growthops.db")
DEFAULT_OUT = Path("demo/output")


def _store(path: str) -> EventStore:
    return EventStore(path)


def cmd_init(args) -> None:
    s = EventStore(args.db)
    print(f"initialized: {args.db}")


def cmd_seed(args) -> None:
    s = EventStore(args.db)
    stats = demo.seed(s, weeks=args.weeks,
                      start_date=args.start or "2026-09-21")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


def cmd_daily(args) -> None:
    s = _store(args.db)
    # T-1 日结指标（简化：取该日为终点的 7 日窗口；M08 由归因引擎注入）
    from datetime import datetime, timedelta
    d = datetime.strptime(args.date, "%Y-%m-%d")
    win = ((d - timedelta(days=7)).strftime("%Y-%m-%d"), args.date)
    m = metrics.compute(s, win[0], win[1])
    plan = orchestrator.daily_inspection(s, args.date, metric_values=m)
    print(json.dumps({
        "date": plan.date, "status": plan.status,
        "findings": [f.__dict__ for f in plan.findings],
        "route_changes": plan.route_changes,
        "escalations": plan.escalations,
    }, ensure_ascii=False, indent=2, default=str))


def cmd_weekly(args) -> None:
    from . import evaluator
    from datetime import datetime, timedelta
    s = _store(args.db)
    d = datetime.strptime(args.date, "%Y-%m-%d")
    this = ((d - timedelta(days=7)).strftime("%Y-%m-%d"), args.date)
    prev = ((d - timedelta(days=14)).strftime("%Y-%m-%d"),
            (d - timedelta(days=7)).strftime("%Y-%m-%d"))
    month = args.month or d.strftime("%Y-%m")
    r = evaluator.weekly_evaluation(s, this, prev, month=month, target=args.target,
                                    today=args.date, service_start=args.service_start,
                                    service_end=args.service_end)
    acts = (s.events(type_="agent_action") + s.events(type_="agent_decision"))[-8:]
    actions = [f"{e.actor.split(':', 1)[1]} → {e.lead_id}: "
               f"{e.payload.get('action') or e.payload.get('decision')}"
               f"{'（' + e.payload['scenario'] + '）' if e.payload.get('scenario') else ''}"
               for e in acts]
    escal = [f"[{e.payload.get('level') or 'P1'}] {e.lead_id}: "
             f"{e.payload.get('reason') or e.payload.get('kind')}"
             f"{'（' + e.payload['category'] + '）' if e.payload.get('category') else ''}"
             for e in s.events(type_="escalation")[-8:]]
    report = evaluator.render_weekly_report(
        r, actions, escal,
        decisions=["单到店成本如超红线，请选择修订方案（见 targets 命令输出）"])
    out = Path(args.out) / f"weekly-report-{args.date}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(json.dumps({"pace": r["pace"], "decomposition": r["decomposition"]["impacts"],
                      "attributed_week": r["attributed_week"],
                      "attributed_prev_week": r["attributed_prev_week"],
                      "report": str(out)}, ensure_ascii=False, indent=2))


def cmd_ledger(args) -> None:
    s = _store(args.db)
    rows = ledger.build_ledger(s, args.month, service_start=args.service_start,
                               service_end=args.service_end, now=args.now,
                               pricing=ledger.Pricing(monthly_target=args.target))
    out = Path(args.out) / f"attribution-ledger-{args.month}.csv"
    ledger.write_ledger_csv(rows, out)
    summary = ledger.monthly_summary(rows)
    summary["file"] = str(out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_targets(args) -> None:
    b = targets.Baseline(
        leads_per_month=args.leads, lead_unit_cost=args.lead_cost,
        eff_rate=args.eff, intent_rate=args.intent, dormant_pool=args.dormant,
        wake_rate=args.wake, invite_rate=args.invite, visit_rate=args.visit)
    tree = targets.build_target_tree(args.visits, args.cost_cap, b,
                                     levers_max={"wake_rate": args.wake_max,
                                                 "invite_rate": args.invite_max,
                                                 "visit_rate": args.visit_max})
    print(json.dumps(tree, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="growthops", description="AI 增长部门 Phase 1 CLI")
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.set_defaults(fn=cmd_init)

    p = sub.add_parser("seed-demo")
    p.add_argument("--weeks", type=int, default=10)
    p.add_argument("--start", default=None)
    p.set_defaults(fn=cmd_seed)

    p = sub.add_parser("daily"); p.add_argument("date")
    p.set_defaults(fn=cmd_daily)

    p = sub.add_parser("weekly"); p.add_argument("date")
    p.add_argument("--month", default=None)
    p.add_argument("--target", type=int, default=100)
    p.add_argument("--service-start", default="2026-10-05")
    p.add_argument("--service-end", default="2027-10-05")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.set_defaults(fn=cmd_weekly)

    p = sub.add_parser("ledger"); p.add_argument("month")
    p.add_argument("--service-start", default="2026-10-05")
    p.add_argument("--service-end", default="2027-10-05")
    p.add_argument("--now", default="2026-12-03")
    p.add_argument("--target", type=int, default=100)
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.set_defaults(fn=cmd_ledger)

    p = sub.add_parser("targets")
    p.add_argument("--visits", type=int, default=100)
    p.add_argument("--cost-cap", type=float, default=300)
    p.add_argument("--leads", type=int, default=800)
    p.add_argument("--lead-cost", type=float, default=40)
    p.add_argument("--eff", type=float, default=0.65)
    p.add_argument("--intent", type=float, default=0.30)
    p.add_argument("--dormant", type=int, default=500)
    p.add_argument("--wake", type=float, default=0.05)
    p.add_argument("--invite", type=float, default=0.55)
    p.add_argument("--visit", type=float, default=0.78)
    p.add_argument("--wake-max", type=float, default=0.09)
    p.add_argument("--invite-max", type=float, default=0.62)
    p.add_argument("--visit-max", type=float, default=0.85)
    p.set_defaults(fn=cmd_targets)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
