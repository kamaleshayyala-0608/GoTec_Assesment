"""Drafts & approval gate. Nothing is ever sent unless the user presses Approve in the UI."""
from __future__ import annotations

import json
import logging
import re

from . import chatlog, tasks as T
from .mcp_client import MCPToolError, MCPUnavailable
from .util import now_iso

log = logging.getLogger("drafts")
EMAIL_RE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


def _public(d: dict) -> dict:
    return {k: d.get(k) for k in ("id", "task_id", "to_addr", "subject", "body", "status", "error")} | {"draft_id": d["id"]}


async def _get(svc, draft_id: int) -> dict | None:
    return await svc.db.one("SELECT * FROM drafts WHERE id=?", (draft_id,))


async def _refresh_card(svc, d: dict):
    msg = await chatlog.set_payload(svc.db, d["message_row_id"], _public(d))
    await svc.hub.broadcast({"type": "draft_update", "message": msg})


async def prepare(svc, to: str, subject: str, body: str, in_reply_to: str | None = None, task_id: int | None = None) -> dict:
    to = (to or "").strip()
    if not EMAIL_RE.match(to):
        raise ValueError(f"'{to}' is not a valid email address")
    if not body.strip():
        raise ValueError("Draft body is empty")
    did, _ = await svc.db.execute(
        "INSERT INTO drafts(task_id,to_addr,subject,body,in_reply_to,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
        (task_id, to, subject.strip()[:200], body.strip(), in_reply_to, "pending", now_iso(), now_iso()))
    d = await _get(svc, did)
    msg = await svc.say("assistant", "draft", f"Draft #{did} to {to}", _public(d))
    await svc.db.execute("UPDATE drafts SET message_row_id=? WHERE id=?", (msg["id"], did))
    # Best effort: also park it in the real Drafts folder so it is visible in the mail client. Never sends.
    try:
        await svc.mcp.call("create_draft", {"to": to, "subject": d["subject"], "body": d["body"], "in_reply_to": in_reply_to or ""}, retries=0)
    except Exception as e:  # noqa: BLE001
        log.info("could not save draft to mailbox: %s", e)
    return await _get(svc, did)


async def approve(svc, draft_id: int, overrides: dict | None = None):
    d = await _get(svc, draft_id)
    if not d or d["status"] in ("sent", "sending", "discarded"):
        return  # idempotent: a double click can never send twice
    ov = overrides or {}
    to = (ov.get("to") or d["to_addr"]).strip()
    subject = (ov.get("subject") or d["subject"]).strip()
    body = (ov.get("body") or d["body"]).strip()
    if not EMAIL_RE.match(to) or not body:
        await svc.db.execute("UPDATE drafts SET status='failed', error=? WHERE id=?", ("Invalid recipient or empty body", draft_id))
        return await _refresh_card(svc, await _get(svc, draft_id))
    # atomic claim → only one sender wins
    _, n = await svc.db.execute(
        "UPDATE drafts SET status='sending', to_addr=?, subject=?, body=?, error=NULL, updated_at=? "
        "WHERE id=? AND status IN ('pending','failed')", (to, subject, body, now_iso(), draft_id))
    if n == 0:
        return
    await _refresh_card(svc, await _get(svc, draft_id))
    try:
        await svc.mcp.call("send_email", {"to": to, "subject": subject, "body": body, "in_reply_to": d["in_reply_to"] or ""}, retries=1)
    except (MCPUnavailable, MCPToolError, Exception) as e:  # noqa: BLE001
        log.warning("send failed: %s", e)
        await svc.db.execute("UPDATE drafts SET status='failed', error=? WHERE id=?", (str(e)[:300], draft_id))
        return await _refresh_card(svc, await _get(svc, draft_id))
    await svc.db.execute("UPDATE drafts SET status='sent', updated_at=? WHERE id=?", (now_iso(), draft_id))
    await _refresh_card(svc, await _get(svc, draft_id))
    note = f"Sent to {to}."
    if d["task_id"]:
        t = await T.get(svc.db, d["task_id"])
        if t and t["status"] in T.OPEN_STATES:
            await svc.close_task(d["task_id"], "done", "Reply sent via assistant")
            note += f" I marked “{t['title']}” as done."
    await svc.say("assistant", "text", note)


async def discard(svc, draft_id: int):
    d = await _get(svc, draft_id)
    if not d or d["status"] in ("sent", "sending", "discarded"):
        return
    await svc.db.execute("UPDATE drafts SET status='discarded', updated_at=? WHERE id=?", (now_iso(), draft_id))
    await _refresh_card(svc, await _get(svc, draft_id))
