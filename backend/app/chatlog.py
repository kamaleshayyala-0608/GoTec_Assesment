"""Single-session chat transcript (one continuous conversation, persisted)."""
from __future__ import annotations

import json

from .db import DB
from .util import now_iso


def _ser(r: dict) -> dict:
    r["payload"] = json.loads(r["payload"]) if r.get("payload") else None
    return r


async def add(db: DB, role: str, kind: str, content: str, payload: dict | None = None) -> dict:
    mid, _ = await db.execute(
        "INSERT INTO messages(role,kind,content,payload,created_at) VALUES(?,?,?,?,?)",
        (role, kind, content, json.dumps(payload) if payload is not None else None, now_iso()))
    return _ser(await db.one("SELECT * FROM messages WHERE id=?", (mid,)))


async def set_payload(db: DB, message_id: int, payload: dict) -> dict:
    await db.execute("UPDATE messages SET payload=? WHERE id=?", (json.dumps(payload), message_id))
    return _ser(await db.one("SELECT * FROM messages WHERE id=?", (message_id,)))


async def recent(db: DB, limit: int = 200) -> list[dict]:
    rows = await db.all("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))
    return [_ser(r) for r in reversed(rows)]


async def after(db: DB, after_id: int, limit: int) -> list[dict]:
    rows = await db.all("SELECT * FROM (SELECT * FROM messages WHERE id>? ORDER BY id DESC LIMIT ?) ORDER BY id",
                        (after_id, limit))
    return [_ser(r) for r in rows]
