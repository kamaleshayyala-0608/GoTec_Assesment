"""Proactive intelligence pipeline.

new mail ─► dedupe ─► cheap filters ─► batched LLM triage (small model, 1 call / ≤10 emails)
        └► for each actionable email: gather related threads via MCP (no LLM)
           ─► one enrichment call (bigger model) that connects the dots
           ─► create / merge task  ─► proactive alert in chat

LLM calls only happen for mail that survives the free filters; failures fall back to heuristics."""
from __future__ import annotations

import json
import logging
import re

from . import heuristics, tasks as T
from .config import settings
from .llm import ENRICH_TOOL, TRIAGE_TOOL, LLMError
from .mcp_client import MCPToolError, MCPUnavailable
from .util import fmt_local, iso, normalize_subject, now_iso, now_utc, parse_iso, thread_key, tz, truncate

log = logging.getLogger("pipeline")

# Automated mail (newsletters, receipts) is skipped for free unless it carries an action signal.
AUTOMATION_SIGNAL = re.compile(
    r"\b(due|deadline|expires?|expiring|overdue|payment|action required|verify|confirm|reminder|invoice|renew|"
    r"approve|approval|urgent|security alert)\b", re.I)
PRIO = {"high": 0, "medium": 1, "low": 2}

TRIAGE_SYSTEM = """You triage a user's incoming email for a proactive personal assistant.
For EACH email decide whether it needs the user's attention: an explicit deadline, a direct request or question
to the user, a pending approval/payment, a meeting needing a response, or a follow-up the user owes.
NOT actionable: newsletters, FYI/status notes, thanks/acknowledgements, marketing, receipts with no action.
Be conservative – false alerts are worse than a slightly late one.
If `existing_task` is present: when its status is done/dismissed, mark actionable ONLY if this email adds a genuinely
NEW request or changes the deadline; when it is open, mark actionable ONLY if the deadline, priority or scope changed.
Resolve relative dates ("tomorrow 5pm", "by Friday") in the user's timezone and return ISO-8601 with UTC offset.
Answer by calling record_triage with exactly one result per email id."""

ENRICH_SYSTEM = """You are the reasoning core of a proactive email assistant. A new actionable email arrived.
Use the RELATED emails (earlier messages, attachments already received, things the user already promised in Sent mail,
conflicting dates) to produce a precise task and a short, useful alert. Only reference facts present in the emails.
Prefer concrete connections ("Priya already sent the pricing sheet yesterday", "you told her you'd share it before Thursday")
over generic summaries. If an existing open task is provided and this email changes it, set is_update=true.
Answer by calling record_task."""


class Pipeline:
    def __init__(self, svc):
        self.svc = svc

    # ── bookkeeping ──
    async def _seen(self, mid: str) -> bool:
        return await self.svc.db.one("SELECT 1 AS x FROM processed WHERE message_id=?", (mid,)) is not None

    async def mark(self, e: dict, verdict: str):
        await self.svc.db.execute(
            "INSERT OR REPLACE INTO processed(message_id,folder,uid,thread_key,verdict,processed_at) VALUES(?,?,?,?,?,?)",
            (e["message_id"], e["folder"], e["uid"], e.get("thread_key") or thread_key(e), verdict, now_iso()))

    # ── entry point ──
    async def ingest(self, emails: list[dict]):
        incoming, outgoing = [], []
        for e in emails:
            if await self._seen(e["message_id"]):
                continue
            e["thread_key"] = thread_key(e)
            e["subject_norm"] = normalize_subject(e["subject"])
            (outgoing if self._is_outgoing(e) else incoming).append(e)

        for e in outgoing:
            await self._handle_outgoing(e)

        candidates = []
        for e in incoming:
            if e.get("is_automated") and not AUTOMATION_SIGNAL.search(f'{e["subject"]} {e.get("snippet", "")}'):
                await self.mark(e, "skipped_automated")
            else:
                candidates.append(e)
        if not candidates:
            return

        existing = {e["message_id"]: await T.find_for_email(self.svc.db, e["thread_key"], e["subject_norm"], e["from_addr"])
                    for e in candidates}
        verdicts = await self._triage(candidates, existing)
        for e in candidates:
            v = verdicts.get(e["message_id"])
            if not v or not v["actionable"]:
                await self.mark(e, "not_actionable")
                continue
            try:
                outcome = await self._create_or_update(e, v)
            except Exception:  # noqa: BLE001
                log.exception("task creation failed for %s", e["message_id"])
                outcome = "error"
            await self.mark(e, outcome)

    @staticmethod
    def _is_outgoing(e: dict) -> bool:
        return e["folder"].lower() in ("sent", settings_sent_folder().lower())

    # ── triage (batched, cheap) ──
    async def _triage(self, emails: list[dict], existing: dict) -> dict[str, dict]:
        out: dict[str, dict] = {}
        llm = self.svc.llm
        for i in range(0, len(emails), settings.triage_batch_size):
            batch = emails[i:i + settings.triage_batch_size]
            res = None
            if llm.available:
                try:
                    res = await self._triage_llm(batch, existing)
                except LLMError as e:
                    log.warning("LLM triage failed, using heuristics: %s", e)
                    await self.svc.push_status()
            if res is None:
                res = self._triage_heuristic(batch, existing)
            out.update(res)
        return out

    async def _triage_llm(self, batch, existing) -> dict[str, dict]:
        items = []
        for n, e in enumerate(batch, 1):
            ex = existing.get(e["message_id"])
            items.append({
                "id": f"e{n}", "from": f'{e["from_name"]} <{e["from_addr"]}>', "subject": e["subject"], "date": e["date"],
                "snippet": truncate(e.get("snippet", ""), 450), "has_attachments": bool(e.get("attachments")),
                "existing_task": {"title": ex["title"], "status": ex["status"], "due_at": ex["due_at"]} if ex else None,
            })
        now_local = now_utc().astimezone(tz()).strftime("%A %Y-%m-%d %H:%M %Z")
        user = f"Current time: {now_local} (timezone {tz()}).\nEmails:\n{json.dumps(items, ensure_ascii=False)}"
        data = await self.svc.llm.forced_tool("triage", settings.triage_model, TRIAGE_SYSTEM, user, TRIAGE_TOOL, 1200)
        by_id = {r.get("id"): r for r in data.get("results", [])}
        out = {}
        for n, e in enumerate(batch, 1):
            r = by_id.get(f"e{n}")
            if r is None:
                out[e["message_id"]] = heuristics.triage_one(e)
                continue
            dl = parse_iso(r.get("deadline_iso"))
            out[e["message_id"]] = {
                "id": e["message_id"], "actionable": bool(r.get("actionable")), "kind": r.get("kind", "request"),
                "title": truncate(r.get("title") or e["subject"], 80), "deadline_iso": iso(dl) if dl else None,
                "requires_reply": bool(r.get("requires_reply")),
                "priority": r.get("priority") if r.get("priority") in PRIO else "medium", "reason": r.get("reason", "")}
        return out

    @staticmethod
    def _triage_heuristic(batch, existing) -> dict[str, dict]:
        out = {}
        for e in batch:
            v = heuristics.triage_one(e)
            ex = existing.get(e["message_id"])
            if ex:  # conservative: avoid re-alerting on a conversation we already track
                if ex["status"] in ("done", "dismissed"):
                    v["actionable"] = False
                else:
                    v["actionable"] = bool(v["actionable"] and v["deadline_iso"] and v["deadline_iso"] != ex["due_at"])
            out[e["message_id"]] = v
        return out

    # ── related context (pure MCP, zero LLM tokens) ──
    async def _related(self, e: dict) -> list[dict]:
        found: dict[str, dict] = {}
        calls = [("get_thread", {"subject": e["subject_norm"] or e["subject"], "limit": 8}),
                 ("search_emails", {"from_addr": e["from_addr"], "since_days": 30, "limit": 5})]
        for name, args in calls:
            try:
                res = await self.svc.mcp.call(name, args, retries=1)
            except (MCPUnavailable, MCPToolError) as err:
                log.warning("related lookup %s failed: %s", name, err)
                continue
            for r in res.get("emails", []):
                if r["message_id"] != e["message_id"] and r["folder"].lower() not in ("drafts", "[gmail]/drafts"):
                    found.setdefault(r["message_id"], r)
        return sorted(found.values(), key=lambda r: r["date"], reverse=True)[:6]

    async def _body(self, e: dict) -> str:
        try:
            full = await self.svc.mcp.call("read_email", {"uid": e["uid"], "folder": e["folder"]}, retries=1)
            return truncate(full.get("body") or e.get("snippet", ""), settings.email_body_chars)
        except (MCPUnavailable, MCPToolError):
            return e.get("snippet", "")

    # ── enrichment (one LLM call per actionable email) ──
    async def _enrich(self, e, body, related, existing, verdict) -> dict:
        if self.svc.llm.available:
            me = settings.email_address.lower()
            rel = [{"message_id": r["message_id"], "direction": "sent by user" if r["from_addr"] == me else "received",
                    "from": r["from_name"] or r["from_addr"], "subject": r["subject"], "date": r["date"],
                    "attachments": r.get("attachments") or [], "snippet": truncate(r.get("snippet", ""), 260)} for r in related]
            now_local = now_utc().astimezone(tz()).strftime("%A %Y-%m-%d %H:%M %Z")
            user = (f"Current time: {now_local}.\n"
                    f"Existing task for this conversation: {json.dumps({k: existing[k] for k in ('title', 'status', 'due_at', 'priority')}) if existing else 'none'}\n"
                    f"Triage hint: {json.dumps({k: verdict[k] for k in ('kind', 'deadline_iso', 'priority', 'requires_reply')})}\n\n"
                    f"NEW EMAIL\nFrom: {e['from_name']} <{e['from_addr']}>\nSubject: {e['subject']}\nDate: {e['date']}\n"
                    f"Attachments: {e.get('attachments') or 'none'}\n\n{body}\n\n"
                    f"RELATED EMAILS (newest first):\n{json.dumps(rel, ensure_ascii=False)}")
            try:
                data = await self.svc.llm.forced_tool("enrich", settings.enrich_model, ENRICH_SYSTEM, user, ENRICH_TOOL, 900)
                data.setdefault("related_message_ids", [])
                data["requires_reply"] = bool(data.get("requires_reply", verdict["requires_reply"]))
                return data
            except LLMError as err:
                log.warning("enrichment failed, using fallback: %s", err)
                await self.svc.push_status()
        return heuristics.enrich_fallback(e, verdict, related)

    # ── task create / merge + alert ──
    async def _create_or_update(self, e: dict, verdict: dict) -> str:
        db = self.svc.db
        existing = await T.find_for_email(db, e["thread_key"], e["subject_norm"], e["from_addr"])
        related = await self._related(e)
        body = await self._body(e)
        data = await self._enrich(e, body, related, existing, verdict)

        due = parse_iso(data.get("due_iso")) or parse_iso(verdict.get("deadline_iso"))
        due_iso = iso(due) if due else None
        keep = set(data.get("related_message_ids") or [])
        related_ui = [{"subject": r["subject"], "from": r["from_name"] or r["from_addr"], "date": r["date"],
                       "message_id": r["message_id"]} for r in related if r["message_id"] in keep]
        priority = data.get("priority") if data.get("priority") in PRIO else verdict["priority"]
        fields = dict(
            subject_norm=e["subject_norm"], sender=e["from_addr"], title=truncate(data.get("title") or verdict["title"], 80),
            summary=data.get("summary"), action=data.get("action"), insight=data.get("insight") or "", priority=priority,
            due_at=due_iso, requires_reply=1 if data.get("requires_reply") else 0, source_message_id=e["message_id"],
            source_uid=e["uid"], source_folder=e["folder"], source_subject=e["subject"], related=related_ui)

        if existing and existing["status"] in T.OPEN_STATES:
            material = (due_iso != existing["due_at"]) or PRIO[priority] < PRIO[existing["priority"]] or bool(data.get("is_update"))
            if not material:
                await T.update(db, existing["id"], related=related_ui or existing["related"])
                return "merged"
            if due_iso != existing["due_at"]:
                fields["reminders_sent"] = T.crossed_thresholds(due, now_utc())
            t = await T.update(db, existing["id"], status="open", snooze_until=None, **fields)
            await self.svc.alert("update", t, data.get("alert_text") or self._template("Updated", t))
            return "alerted_update"

        t = await T.create(db, thread_key=e["thread_key"], reminders_sent=T.crossed_thresholds(due, now_utc()), **fields)
        await self.svc.alert("new", t, data.get("alert_text") or self._template("New", t))
        return "alerted"

    @staticmethod
    def _template(label: str, t: dict) -> str:
        due = f" Due **{fmt_local(parse_iso(t['due_at']))}**." if t.get("due_at") else ""
        return f"**{t['title']}** — from {t.get('sender') or 'unknown'}.{due} {t.get('action') or ''}".strip()

    # ── sent mail: detect that the user already handled something ──
    async def _handle_outgoing(self, e: dict):
        me = settings.email_address.lower()
        recips = {a.lower() for a in (e.get("to") or []) + (e.get("cc") or [])} - {me}
        if not recips:  # note-to-self / test mail: not a real reply
            return await self.mark(e, "outgoing_ignored")
        for t in await T.open_reply_tasks_for_thread(self.svc.db, e["thread_key"], e["subject_norm"]):
            if t["sender"] and t["sender"] not in recips:
                continue
            t = await self.svc.close_task(t["id"], "done", "You replied (detected in Sent mail)")
            await self.svc.alert("autoclose", t, f"You replied to **{t['title']}**, so I've marked it done. "
                                                 f"Say “reopen” if it still needs something from you.")
        await self.mark(e, "outgoing")


def settings_sent_folder() -> str:
    import os
    return os.getenv("SENT_FOLDER", "[Gmail]/Sent Mail") if settings.email_backend == "imap" else "Sent"
