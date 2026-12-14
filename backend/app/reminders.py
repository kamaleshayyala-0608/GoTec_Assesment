"""Deadline reminders & snooze expiry. Pure code + templates: zero LLM tokens, fires each threshold once."""
from __future__ import annotations

import asyncio
import logging

from . import tasks as T
from .config import settings
from .util import fmt_local, human_delta, now_utc, parse_iso

log = logging.getLogger("reminders")


def reminder_text(t: dict, label: str, delta) -> str:
    due = fmt_local(parse_iso(t["due_at"]))
    nxt = " Want me to draft the reply?" if t.get("requires_reply") else ""
    if label == "overdue":
        return f"**Overdue:** {t['title']} was due {due} ({human_delta(delta)} ago).{nxt}"
    return f"**Due in {human_delta(delta)}:** {t['title']} (due {due}).{nxt}"


class Reminders:
    def __init__(self, svc):
        self.svc = svc

    async def run(self):
        log.info("reminder loop started (every %ss)", settings.reminder_interval)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("reminder tick failed")
            await asyncio.sleep(settings.reminder_interval)

    async def tick(self):
        db, now = self.svc.db, now_utc()
        for t in await T.list_open(db):
            if t["status"] == "snoozed":
                until = parse_iso(t["snooze_until"])
                if until and until <= now:
                    t = await T.update(db, t["id"], status="open", snooze_until=None)
                    await self.svc.alert("reminder", t, f"**Snooze ended:** {t['title']}"
                                         + (f" (due {fmt_local(parse_iso(t['due_at']))})." if t["due_at"] else "."))
                continue
            due = parse_iso(t["due_at"])
            if not due:
                continue
            crossed = T.crossed_thresholds(due, now)
            sent = set(t["reminders_sent"])
            fresh = [c for c in crossed if c not in sent]
            if not fresh:
                continue
            t = await T.update(db, t["id"], reminders_sent=sorted(sent | set(crossed)))
            await self.svc.alert("reminder", t, reminder_text(t, fresh[0], due - now))
