from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import settings


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings.user_timezone)
    except Exception:
        return ZoneInfo("UTC")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def now_iso() -> str:
    return iso(now_utc())


def parse_iso(s: str | None) -> datetime | None:
    """Parse ISO-8601 → aware UTC datetime. Naive values are read in the user's timezone."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=tz())
    return d.astimezone(timezone.utc)


def fmt_local(dt: datetime | None) -> str:
    if not dt:
        return "no deadline"
    return dt.astimezone(tz()).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")


def human_delta(td: timedelta) -> str:
    secs = int(abs(td.total_seconds()))
    if secs < 90:
        return "under a minute"
    if secs < 3600:
        return f"{secs // 60} minutes"
    if secs < 86400:
        h = round(secs / 3600)
        return f"{h} hour{'s' if h != 1 else ''}"
    d = round(secs / 86400)
    return f"{d} day{'s' if d != 1 else ''}"


_SUBJ_RE = re.compile(r"^\s*((re|fwd?|fw|aw|sv)\s*:\s*)+", re.I)


def normalize_subject(s: str | None) -> str:
    return re.sub(r"\s+", " ", _SUBJ_RE.sub("", s or "")).strip().lower()


def thread_key(e: dict) -> str:
    """Root message-id of the conversation (References[0] → In-Reply-To → own id)."""
    refs = e.get("references") or []
    return (refs[0] if refs else None) or e.get("in_reply_to") or e["message_id"]


def truncate(s: str | None, n: int) -> str:
    s = s or ""
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"
