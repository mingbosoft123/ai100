"""月度归因台账（docs/03 附录 A §A6）：系统生成、双源校验、定价结算。"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .attribution import ATTRIBUTED, VisitVerdict, evaluate_month
from .events import EventStore


@dataclass
class Pricing:
    """docs/03 第三条 3.1 模式 A：起步 ≤60 →150；标准 61–120 →130；规模 >120 →110。
    超出月目标部分再降 10%（第九条 9.3）。"""
    tiers: tuple[tuple[int, float], ...] = ((60, 150.0), (120, 130.0), (10**9, 110.0))
    monthly_target: int = 100

    def unit_price(self, month_count: int) -> float:
        for cap, price in self.tiers:
            if month_count <= cap:
                return price
        return self.tiers[-1][1]

    def settle(self, attributed_in_month: list[VisitVerdict]) -> list[float]:
        """逐单结算：超额部分单价 ×0.9。"""
        n = len(attributed_in_month)
        price = self.unit_price(n)
        out = []
        for i, _ in enumerate(attributed_in_month):
            p = price * 0.9 if i >= self.monthly_target else price
            out.append(round(p, 1))
        return out


def build_ledger(store: EventStore, month: str, *, service_start: str, service_end: str,
                 now: str, pricing: Pricing | None = None,
                 config: dict | None = None) -> list[dict]:
    """生成台账行（按到店核销时间排序）。评估基准 now 早于观察期时，尾部显示暂挂。"""
    pricing = pricing or Pricing()
    verdicts = evaluate_month(store, month, service_start=service_start,
                              service_end=service_end, now=now, config=config)
    attributed = [v for v in verdicts if v.verdict == ATTRIBUTED]
    prices = pricing.settle(attributed)

    rows = []
    ai = 0
    for v in sorted(verdicts, key=lambda x: x.visit_ts):
        lead = store.get_lead(v.lead_id) or {}
        row = v.as_row(month)
        row["渠道"] = lead.get("channel", "")
        if v.verdict == ATTRIBUTED:
            row["结算单价(元)"] = prices[ai]
            row["结算金额(元)"] = prices[ai]
            ai += 1
        else:
            row["结算单价(元)"] = 0
            row["结算金额(元)"] = 0
        rows.append(row)
    return rows


LEDGER_COLUMNS = ["月份", "lead_id", "自然人标识", "渠道", "关键触达类型", "有效触达次数",
                  "预约创建时间", "预约状态", "到店核销时间", "首消费金额(元)", "归因判定",
                  "判定依据编号", "结算单价(元)", "结算金额(元)", "争议标记", "争议编号", "备注"]


def write_ledger_csv(rows: list[dict], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**{c: r.get(c, "") for c in LEDGER_COLUMNS}})
    return p


def monthly_summary(rows: list[dict]) -> dict:
    attributed = [r for r in rows if r["归因判定"].startswith("AI归因")]
    excluded = [r for r in rows if r["归因判定"].startswith("排除")]
    pending = [r for r in rows if r["归因判定"].startswith("疑似无效")]
    return {
        "visits_total_checkin": len(rows),
        "attributed": len(attributed),
        "excluded": len(excluded),
        "pending": len(pending),
        "settle_amount": sum(r["结算金额(元)"] for r in attributed),
        "excluded_by_rule": sorted({r["判定依据编号"] for r in excluded}),
        "suspicious_ratio": round(len(pending) / max(1, len(rows)), 3),
    }
