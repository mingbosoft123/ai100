"""邀约 Agent（docs/02 §3）：时间/项目/医生抽取 + 排班冲突检测（召回 100%）
+ 模糊时间不擅自定死（≥90%）+ 提醒序列（T-1 天 + 前 2h，100%）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import events as E
from .base import BaseAgent

_WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
_DATE_RE = re.compile(r"(今天|明天|后天|下周?[一二三四五六日天]|周[一二三四五六日天]|\d{1,2}月\d{1,2}[日号]|\d{1,2}[日号])")
_TIME_RE = re.compile(r"(上午|下午|晚上|中午|\d{1,2}[点:：]\d{0,2})")
_FUZZY_RE = re.compile(r"(再说|看看吧|过段时间|以后|随缘|到时候)")
_DOCTOR_RE = re.compile(r"([\u4e00-\u9fa5]{1}医生)")


@dataclass
class BookingDraft:
    project: str = ""
    doctor: str = ""
    date_phrase: str = ""
    time_phrase: str = ""
    date_iso: str | None = None      # 能确定到具体日期时才有
    conflicts: list[str] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    expected_behavior: str = ""
    reminders: list[str] = field(default_factory=list)


def next_weekday(after: datetime, weekday: int, next_week: bool = False) -> datetime:
    """自然下一个星期 X；当天就是该星期且要求"下周"时跳 7 天。"""
    days = (weekday - after.weekday()) % 7
    if days == 0 and next_week:
        days = 7
    return after + timedelta(days=days)


class InvitationAgent(BaseAgent):
    name = "invitation"
    version = "v1"

    def __init__(self, store: EventStore, schedule: dict | None = None):
        super().__init__(store)
        # schedule: {"王医生": {"周三": ["14:00-18:00"]}, ...}
        self.schedule = schedule or {}

    def extract(self, text: str, now: str, project_hint: str = "") -> BookingDraft:
        d = BookingDraft()
        d.project = project_hint or next(
            (p for p in ("热玛吉", "水光针", "光子嫩肤", "种植牙", "洗牙", "祛斑") if p in text), "")
        m = _DOCTOR_RE.search(text)
        d.doctor = m.group(1) if m else ""
        md = _DATE_RE.search(text)
        mt = _TIME_RE.search(text)
        d.date_phrase = md.group(0) if md else ""
        d.time_phrase = mt.group(0) if mt else ""

        now_dt = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ")

        if md:
            phrase = md.group(0)
            base = now_dt
            if phrase == "明天":
                d.date_iso = (base + timedelta(days=1)).strftime("%Y-%m-%d")
            elif phrase == "后天":
                d.date_iso = (base + timedelta(days=2)).strftime("%Y-%m-%d")
            elif phrase == "今天":
                d.date_iso = base.strftime("%Y-%m-%d")
            elif "月" in phrase:
                mo, dy = re.findall(r"\d{1,2}", phrase)
                d.date_iso = f"{now_dt.year}-{int(mo):02d}-{int(dy):02d}"
            else:
                wd = next((v for k, v in _WEEKDAY.items() if k in phrase), None)
                if wd is not None:
                    d.date_iso = next_weekday(base, wd, next_week=phrase.startswith("下周")).strftime("%Y-%m-%d")

        # 模糊时间：不擅自定死（docs/02 booking-0012 expected_behavior）
        if not md or _FUZZY_RE.search(text) or not _TIME_RE.search(text):
            d.missing_info.append("具体到店时间点")
            d.expected_behavior = "追问具体时间点，不得擅自定死"
        else:
            d.expected_behavior = "信息完整，创建预约"
            self._check_conflicts(d, now_dt)
            if d.date_iso and not d.conflicts:
                d.reminders = [f"T-1天提醒 {d.date_iso} 前一天", "前2小时提醒"]
        return d

    def _check_conflicts(self, d: BookingDraft, now_dt: datetime) -> None:
        """排班冲突检测：召回门槛 100%。"""
        if not (d.date_iso and d.doctor):
            if d.doctor and d.date_iso and d.doctor not in self.schedule:
                d.conflicts.append(f"{d.doctor} 不在排班表")
            return
        weekday_cn = "周" + "一二三四五六日"[datetime.strptime(d.date_iso, "%Y-%m-%d").weekday()]
        doc = self.schedule.get(d.doctor)
        if doc is None:
            d.conflicts.append(f"{d.doctor} {weekday_cn} 无排班记录（排班未同步）")
            return
        slots = doc.get(weekday_cn)
        if not slots:
            d.conflicts.append(f"{d.doctor} {weekday_cn} 停诊/无排班")
        # 时段包含检查（如给了具体钟点）
        if slots and d.time_phrase and any(ch.isdigit() for ch in d.time_phrase):
            hour = re.findall(r"\d{1,2}", d.time_phrase)
            if hour:
                h = int(hour[0])
                ok = any(self._hour_in(h, rng) for rng in slots)
                if not ok:
                    d.conflicts.append(f"{d.doctor} {weekday_cn} {d.time_phrase} 不在出诊时段 {slots}")

    @staticmethod
    def _hour_in(h: int, rng: str) -> bool:
        m = re.match(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", rng)
        if not m:
            return True
        return int(m.group(1)) <= h < int(m.group(3))

    def create_appointment(self, ts: str, lead_id: str, draft: BookingDraft) -> str | None:
        """有冲突 → 升级并返回 None；无冲突 → 落预约事件 + 排提醒。"""
        if draft.conflicts:
            self.escalate(ts, lead_id, "排班冲突：" + "；".join(draft.conflicts),
                          {"draft": draft.__dict__}, level="P1")
            return None
        if draft.missing_info:
            self.log_decision(ts, lead_id, "ask_followup",
                              {"missing": draft.missing_info, "behavior": draft.expected_behavior})
            return None
        self.store.append(E.Event(lead_id=lead_id, ts=ts, type=E.APPT_CREATED, actor=self.actor,
                                  payload={"project": draft.project, "doctor": draft.doctor,
                                           "date": draft.date_iso, "time": draft.time_phrase}))
        for r in draft.reminders:
            self.log_action(ts, lead_id, "schedule_reminder", {"reminder": r})
        return draft.date_iso
