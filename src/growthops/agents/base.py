"""Agent 基类：置信度转人工（P6）、版本号事件（P4）、LLM 后端适配。"""
from __future__ import annotations

from dataclasses import dataclass, field

from .. import events as E
from ..events import EventStore

CONFIDENCE_THRESHOLD = 0.7   # < 0.7 强制转人工（docs/00 风险 1 的对冲）


@dataclass
class AgentOutput:
    content: str = ""
    meta: dict = field(default_factory=dict)
    confidence: float = 1.0
    escalate: bool = False
    escalate_reason: str = ""

    @property
    def needs_human(self) -> bool:
        return self.escalate or self.confidence < CONFIDENCE_THRESHOLD


class BaseAgent:
    """所有执行 Agent 的公共骨架。每个动作写事件（actor=agent:{name}:{version}）。"""

    name = "base"
    version = "v1"
    llm = None  # 可注入 LLM 后端（agents/llm.py），None = 纯规则模式

    def __init__(self, store: EventStore):
        self.store = store

    @property
    def actor(self) -> str:
        return f"agent:{self.name}:{self.version}"

    def log_action(self, ts: str, lead_id: str, action: str, payload: dict,
                   refs: list | None = None) -> str:
        p = dict(payload)
        p["action"] = action
        return self.store.append(E.Event(
            lead_id=lead_id, ts=ts, type=E.AGENT_ACTION, actor=self.actor,
            payload=p, refs=refs or [],
        ))

    def log_decision(self, ts: str, lead_id: str, decision: str, payload: dict) -> str:
        p = dict(payload)
        p["decision"] = decision
        return self.store.append(E.Event(
            lead_id=lead_id, ts=ts, type=E.AGENT_DECISION, actor=self.actor, payload=p,
        ))

    def escalate(self, ts: str, lead_id: str, reason: str, payload: dict | None = None,
                 level: str = "P1") -> str:
        return self.store.append(E.Event(
            lead_id=lead_id, ts=ts, type=E.ESCALATION, actor=self.actor,
            payload={"reason": reason, "level": level, **(payload or {})},
        ))
