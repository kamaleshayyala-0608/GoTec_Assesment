"""LLM-free fallback + cheap pre-filters. Keeps the assistant useful when the LLM is down/unconfigured."""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta

from .util import iso, normalize_subject, now_utc, tz

REQUEST_RE = re.compile(
    r"\b(please|can you|could you|would you|need (you )?to|kindly|let me know|action required|approve|approval|"
    r"confirm|send (me|us|over)|review|follow(ing)? up|reminder|urgent|asap|sign[- ]?off|waiting (for|on)|"
    r"due|deadline|overdue)\b", re.I)
DEADLINE_HINT = re.compile(r"\b(by|before|due|deadline|until|eod|end of day|tomorrow|today|tonight|asap|"
                           r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}(:\d\d)?\s?(am|pm))\b", re.I)
URGENT_RE = re.compile(r"\b(urgent|asap|immediately|overdue|final notice)\b", re.I)
THANKS_RE = re.compile(r"^\s*(thanks|thank you|thx|cheers|got it|noted|great,? thanks)\b", re.I)


def extract_deadline(text: str) -> str | None:
    text = (text or "")[:1500]
    now_local = now_utc().astimezone(tz())
    if re.search(r"\b(eod|end of (the )?day)\b", text, re.I):
        d = datetime.combine(now_local.date(), time(17, 0), tzinfo=tz())
        return iso(d if d > now_local else d + timedelta(days=1))
    try:
        import dateparser.search
        found = dateparser.search.search_dates(
            text, settings={"PREFER_DATES_FROM": "future", "RELATIVE_BASE": now_local.replace(tzinfo=None),
                            "TIMEZONE": str(tz()), "RETURN_AS_TIMEZONE_AWARE": True}) or []
    except Exception:
        return None
    future = []
    for phrase, dt in found:
        if len(phrase) < 4 or not DEADLINE_HINT.search(phrase + " " + text[max(0, text.find(phrase) - 25): text.find(phrase)]):
            continue
        if dt.astimezone(tz()) > now_local:
            future.append(dt)
    return iso(min(future)) if future else None


def triage_one(email: dict) -> dict:
    text = f'{email.get("subject", "")}. {email.get("snippet", "")}'
    actionable = bool(REQUEST_RE.search(text)) and not THANKS_RE.search(email.get("snippet", ""))
    deadline = extract_deadline(text) if actionable else None
    priority = "high" if URGENT_RE.search(text) else "medium"
    if deadline:
        from .util import parse_iso
        if (parse_iso(deadline) - now_utc()) < timedelta(hours=26):
            priority = "high"
    return {
        "id": email["message_id"], "actionable": actionable, "kind": "request",
        "title": re.sub(r"\s+", " ", re.sub(r"^\s*((re|fwd?|fw)\s*:\s*)+", "", email.get("subject", ""), flags=re.I)).strip()[:80] or "Follow up",
        "deadline_iso": deadline, "requires_reply": "?" in text or bool(re.search(r"\b(reply|let me know|send)\b", text, re.I)),
        "priority": priority, "reason": "heuristic",
    }


def enrich_fallback(email: dict, verdict: dict, related: list[dict]) -> dict:
    n = len(related)
    insight = f"{n} related email{'s' if n != 1 else ''} in this conversation." if n else ""
    return {
        "title": verdict.get("title") or email["subject"], "summary": email.get("snippet", "")[:240],
        "action": "Review and respond", "due_iso": verdict.get("deadline_iso"),
        "priority": verdict.get("priority", "medium"), "requires_reply": verdict.get("requires_reply", False),
        "related_message_ids": [r["message_id"] for r in related], "insight": insight, "is_update": False,
        "alert_text": None,
    }


__all__ = ["triage_one", "enrich_fallback", "extract_deadline", "normalize_subject"]
