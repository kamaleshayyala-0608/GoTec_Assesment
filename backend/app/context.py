"""Conversation context: rolling summary + recent window + a compact live state snapshot.
Keeps prompts small no matter how long the single session runs."""
from __future__ import annotations

import logging

from . import chatlog, tasks as T
from .config import settings
from .llm import LLMError
from .util import fmt_local, human_delta, now_utc, parse_iso, tz

log = logging.getLogger("context")

SUMMARY_SYSTEM = ("You maintain a running memory for an email assistant chat. Merge the previous summary with the new "
                  "messages into ONE compact summary (<= 180 words): user preferences, decisions, tasks discussed "
                  "(with #ids), drafts sent/discarded, open questions. No fluff.")


def to_llm_text(row: dict) -> tuple[str, str] | None:
    k, role, c, p = row["kind"], row["role"], row["content"], row.get("payload") or {}
    if k == "alert":
        return "assistant", f"[Proactive alert · task #{p.get('task_id')}] {c}"
    if k == "draft":
        return "assistant", (f"[Draft #{p.get('draft_id')} to {p.get('to_addr')} · subject “{p.get('subject')}” · "
                             f"status {p.get('status')}]\n{(p.get('body') or '')[:700]}")
    if k == "note":
        return "user", f"[UI event] {c}"
    return role, c


async def build(svc) -> tuple[str, list[dict]]:
    upto = int(await svc.db.kv_get("summary_upto", 0))
    summary = await svc.db.kv_get("summary", "")
    rows = await chatlog.after(svc.db, upto, settings.history_window)
    msgs: list[dict] = []
    for r in rows:
        t = to_llm_text(r)
        if not t:
            continue
        role, text = t
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    if msgs and msgs[0]["role"] == "assistant":
        msgs.insert(0, {"role": "user", "content": "(session start)"})
    return summary, msgs


async def state_snapshot(svc) -> str:
    now = now_utc()
    lines = [f"Current time: {now.astimezone(tz()).strftime('%A %Y-%m-%d %H:%M %Z')}. User: {settings.user_name}. "
             f"Mailbox: {settings.email_address}."]
    open_tasks = await T.list_open(svc.db)
    lines.append("OPEN TASKS:" + ("" if open_tasks else " none"))
    for t in open_tasks[:15]:
        due = parse_iso(t["due_at"])
        when = "no deadline" if not due else (f"due {fmt_local(due)} (in {human_delta(due - now)})" if due > now
                                              else f"OVERDUE since {fmt_local(due)}")
        snooze = f" [snoozed until {fmt_local(parse_iso(t['snooze_until']))}]" if t["status"] == "snoozed" else ""
        lines.append(f"- #{t['id']} [{t['priority']}] {t['title']} — {when}{snooze}; from {t.get('sender')}; "
                     f"reply needed: {'yes' if t['requires_reply'] else 'no'}; thread subject: “{t.get('source_subject')}”")
    closed = await T.recently_closed(svc.db, 6)
    if closed:
        lines.append("RECENTLY CLOSED (never re-raise these unless a genuinely new request arrives):")
        lines += [f"- #{t['id']} {t['title']} — {t['status']} ({t.get('close_reason') or ''})" for t in closed]
    return "\n".join(lines)


async def maybe_summarize(svc):
    """Fold old turns into the rolling summary (one cheap call, only when the window overflows)."""
    if not svc.llm.available:
        return
    upto = int(await svc.db.kv_get("summary_upto", 0))
    rows = await chatlog.after(svc.db, upto, 500)
    if len(rows) <= settings.summary_trigger:
        return
    old = rows[:-settings.summary_keep]
    text = "\n".join(f"{r['role']}: {t[1][:400]}" for r in old if (t := to_llm_text(r)))
    prev = await svc.db.kv_get("summary", "")
    try:
        new = await svc.llm.text("summary", settings.triage_model, SUMMARY_SYSTEM,
                                 f"Previous summary:\n{prev or '(none)'}\n\nNew messages:\n{text}", 400)
    except LLMError as e:
        log.warning("summary failed: %s", e)
        return
    await svc.db.kv_set("summary", new)
    await svc.db.kv_set("summary_upto", old[-1]["id"])
    log.info("summarised %d messages", len(old))
