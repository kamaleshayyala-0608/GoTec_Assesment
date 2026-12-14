"""Task repository: the assistant's durable memory of what needs attention (and what doesn't)."""
from __future__ import annotations

import json
from datetime import datetime

from .db import DB
from .util import now_iso, parse_iso

JSON_FIELDS = ("related", "reminders_sent")
THRESHOLDS = [("overdue", 0), ("1h", 3600), ("3h", 3 * 3600), ("24h", 24 * 3600)]  # ascending urgency
OPEN_STATES = ("open", "snoozed")


def _row(r: dict | None) -> dict | None:
    if not r:
        return None
    for f in JSON_FIELDS:
        try:
            r[f] = json.loads(r[f]) if r.get(f) else []
        except json.JSONDecodeError:
            r[f] = []
    r["requires_reply"] = bool(r.get("requires_reply"))
    return r


def crossed_thresholds(due: datetime | None, now: datetime) -> list[str]:
    if not due:
        return []
    secs = (due - now).total_seconds()
    return [label for label, t in THRESHOLDS if secs <= t]


async def create(db: DB, **f) -> dict:
    ts = now_iso()
    f.setdefault("status", "open")
    f["created_at"] = f["updated_at"] = ts
    for k in JSON_FIELDS:
        if k in f:
            f[k] = json.dumps(f[k])
    cols = ", ".join(f)
    marks = ", ".join("?" for _ in f)
    tid, _ = await db.execute(f"INSERT INTO tasks({cols}) VALUES({marks})", tuple(f.values()))
    return await get(db, tid)


async def get(db: DB, task_id: int) -> dict | None:
    return _row(await db.one("SELECT * FROM tasks WHERE id=?", (task_id,)))


async def update(db: DB, task_id: int, **f) -> dict | None:
    f["updated_at"] = now_iso()
    for k in JSON_FIELDS:
        if k in f:
            f[k] = json.dumps(f[k])
    sets = ", ".join(f"{k}=?" for k in f)
    await db.execute(f"UPDATE tasks SET {sets} WHERE id=?", (*f.values(), task_id))
    return await get(db, task_id)


_ORDER = ("ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, "
          "due_at IS NULL, due_at, id")


async def list_open(db: DB) -> list[dict]:
    rows = await db.all(f"SELECT * FROM tasks WHERE status IN ('open','snoozed') {_ORDER}")
    return [_row(r) for r in rows]


async def list_by_status(db: DB, status: str | None, limit: int = 30) -> list[dict]:
    if status in (None, "all"):
        rows = await db.all(f"SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,))
    elif status == "open":
        return (await list_open(db))[:limit]
    else:
        rows = await db.all("SELECT * FROM tasks WHERE status=? ORDER BY closed_at DESC, id DESC LIMIT ?", (status, limit))
    return [_row(r) for r in rows]


async def recently_closed(db: DB, limit: int = 6) -> list[dict]:
    rows = await db.all("SELECT * FROM tasks WHERE status IN ('done','dismissed') ORDER BY closed_at DESC LIMIT ?", (limit,))
    return [_row(r) for r in rows]


async def find_for_email(db: DB, thread_key: str, subject_norm: str, sender: str | None = None) -> dict | None:
    """Most recent task attached to this conversation (by thread id, or same subject + sender)."""
    r = await db.one("SELECT * FROM tasks WHERE thread_key=? ORDER BY id DESC LIMIT 1", (thread_key,))
    if not r and subject_norm and sender:
        r = await db.one("SELECT * FROM tasks WHERE subject_norm=? AND sender=? ORDER BY id DESC LIMIT 1",
                         (subject_norm, sender))
    return _row(r)


async def open_reply_tasks_for_thread(db: DB, thread_key: str, subject_norm: str) -> list[dict]:
    rows = await db.all(
        "SELECT * FROM tasks WHERE status IN ('open','snoozed') AND requires_reply=1 AND "
        "(thread_key=? OR subject_norm=?)", (thread_key, subject_norm))
    return [_row(r) for r in rows]


async def close(db: DB, task_id: int, status: str, reason: str = "") -> dict | None:
    return await update(db, task_id, status=status, close_reason=reason, closed_at=now_iso(), snooze_until=None)


def public(t: dict) -> dict:
    keep = ("id", "title", "summary", "action", "insight", "status", "priority", "due_at", "requires_reply",
            "source_subject", "sender", "related", "snooze_until", "close_reason")
    return {k: t.get(k) for k in keep}
