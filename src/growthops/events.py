"""统一事件模型（docs/01 §2.1）。

硬规则：
1. event 表 append-only，只追加、不可改（SQLite 触发器强制）。
2. 所有 Agent 输出也是事件，actor = agent:{name}:{version}，无版本号的输出无法回归。
3. 核销/成交/退款事件只允许 actor = clinic_system（docs/03 归因规则 R-06）。
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# ---- 事件类型（与 docs/01 §2.1 一致） ----
MSG_IN = "message_in"
MSG_OUT = "message_out"
CALL = "call"
APPT_CREATED = "appointment_created"
APPT_KEPT = "appointment_kept"
APPT_NO_SHOW = "appointment_no_show"
VISIT_CHECKIN = "visit_checkin"
DEAL = "deal"
REFUND = "refund"
OPT_OUT = "opt_out"
AGENT_ACTION = "agent_action"
AGENT_DECISION = "agent_decision"
ESCALATION = "escalation"
CORRECTION = "correction"

ALL_TYPES = {
    MSG_IN, MSG_OUT, CALL, APPT_CREATED, APPT_KEPT, APPT_NO_SHOW,
    VISIT_CHECKIN, DEAL, REFUND, OPT_OUT, AGENT_ACTION, AGENT_DECISION,
    ESCALATION, CORRECTION,
}

# 只有 clinic_system 可以录入到店/成交/退款事实
CLINIC_ONLY_TYPES = {VISIT_CHECKIN, APPT_KEPT, APPT_NO_SHOW, DEAL, REFUND}

_ACTOR_RE = re.compile(r"^(customer|clinic_system|human:[a-z_]+|agent:[a-z_]+:v\d+(\.\d+)*)$")


def now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Event:
    lead_id: str
    ts: str            # ISO 8601, e.g. 2026-12-05T15:30:00Z
    type: str
    actor: str         # customer | clinic_system | human:{role} | agent:{name}:{version}
    payload: dict = field(default_factory=dict)
    refs: list = field(default_factory=list)
    event_id: str = ""

    def validate(self) -> None:
        if self.type not in ALL_TYPES:
            raise ValueError(f"unknown event type: {self.type!r}")
        if not _ACTOR_RE.match(self.actor):
            raise ValueError(f"bad actor format: {self.actor!r} "
                             f"(must be customer/clinic_system/human:role/agent:name:vX)")
        if self.type in CLINIC_ONLY_TYPES and self.actor != "clinic_system":
            raise ValueError(f"{self.type} events only allow actor=clinic_system (rule R-06), got {self.actor!r}")
        if not self.lead_id:
            raise ValueError("lead_id required")
        # ts 可解析
        datetime.strptime(self.ts, "%Y-%m-%dT%H:%M:%SZ")


class EventStore:
    """SQLite 事件存储。error 时抛 ValueError；写路径只提供 append。"""

    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    # ---------- schema ----------
    def _init_schema(self) -> None:
        c = self.conn
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS lead (
                lead_id       TEXT PRIMARY KEY,
                person_id     TEXT NOT NULL,          -- 自然人标识（手机号哈希等）
                channel       TEXT NOT NULL,
                first_touch_at TEXT,
                owner_stage   TEXT DEFAULT 'ai',      -- ai / human / idle
                intent_grade  TEXT,                   -- A/B/C/D/invalid
                tags          TEXT DEFAULT '[]',      -- JSON 数组
                created_at    TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS event (
                seq      INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                lead_id  TEXT NOT NULL REFERENCES lead(lead_id),
                ts       TEXT NOT NULL,
                type     TEXT NOT NULL,
                actor    TEXT NOT NULL,
                payload  TEXT NOT NULL DEFAULT '{}',
                refs     TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS idx_event_lead ON event(lead_id, ts);
            CREATE INDEX IF NOT EXISTS idx_event_type_ts ON event(type, ts);
            -- append-only 强制
            CREATE TRIGGER IF NOT EXISTS event_no_update BEFORE UPDATE ON event
                BEGIN SELECT RAISE(ABORT, 'event table is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS event_no_delete BEFORE DELETE ON event
                BEGIN SELECT RAISE(ABORT, 'event table is append-only'); END;
            """
        )
        c.commit()

    # ---------- lead ----------
    def upsert_lead(self, lead_id: str, person_id: str, channel: str,
                    created_at: str, first_touch_at: str | None = None,
                    owner_stage: str = "ai", intent_grade: str | None = None,
                    tags: list | None = None) -> None:
        c = self.conn
        c.execute(
            """INSERT INTO lead (lead_id, person_id, channel, first_touch_at, owner_stage,
                                 intent_grade, tags, created_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(lead_id) DO UPDATE SET
                 owner_stage=excluded.owner_stage,
                 intent_grade=COALESCE(excluded.intent_grade, lead.intent_grade),
                 tags=excluded.tags""",
            (lead_id, person_id, channel, first_touch_at, owner_stage,
             intent_grade, json.dumps(tags or [], ensure_ascii=False), created_at),
        )
        c.commit()

    def get_lead(self, lead_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM lead WHERE lead_id=?", (lead_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["tags"] = json.loads(d["tags"])
        return d

    def set_intent_grade(self, lead_id: str, grade: str) -> None:
        self.conn.execute("UPDATE lead SET intent_grade=? WHERE lead_id=?", (grade, lead_id))
        self.conn.commit()

    # ---------- event ----------
    def append(self, ev: Event) -> str:
        ev.validate()
        if not self.get_lead(ev.lead_id):
            raise ValueError(f"lead not found: {ev.lead_id}")
        ev.event_id = ev.event_id or uuid.uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO event (event_id, lead_id, ts, type, actor, payload, refs) VALUES (?,?,?,?,?,?,?)",
            (ev.event_id, ev.lead_id, ev.ts, ev.type, ev.actor,
             json.dumps(ev.payload, ensure_ascii=False), json.dumps(ev.refs, ensure_ascii=False)),
        )
        self.conn.commit()
        return ev.event_id

    # ---------- 查询 ----------
    def events(self, lead_id: str | None = None, type_: str | None = None,
               ts_from: str | None = None, ts_to: str | None = None) -> list[Event]:
        q, args = "SELECT * FROM event WHERE 1=1", []
        if lead_id:
            q += " AND lead_id=?"; args.append(lead_id)
        if type_:
            q += " AND type=?"; args.append(type_)
        if ts_from:
            q += " AND ts>=?"; args.append(ts_from)
        if ts_to:
            q += " AND ts<?"; args.append(ts_to)
        q += " ORDER BY ts, seq"
        out = []
        for r in self.conn.execute(q, args):
            out.append(Event(
                lead_id=r["lead_id"], ts=r["ts"], type=r["type"], actor=r["actor"],
                payload=json.loads(r["payload"]), refs=json.loads(r["refs"]), event_id=r["event_id"],
            ))
        return out

    def lead_ids(self) -> list[str]:
        return [r["lead_id"] for r in self.conn.execute("SELECT lead_id FROM lead ORDER BY created_at")]

    def leads_created_between(self, start: str, end: str) -> list[dict]:
        """start/end 为 ISO 日期（YYYY-MM-DD）。"""
        rows = self.conn.execute(
            "SELECT * FROM lead WHERE substr(created_at,1,10)>=? AND substr(created_at,1,10)<? ORDER BY created_at",
            (start, end),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["tags"] = json.loads(d["tags"])
            out.append(d)
        return out
