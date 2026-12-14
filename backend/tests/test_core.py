from datetime import datetime, timedelta, timezone

from app import heuristics, tasks as T
from app.util import normalize_subject, thread_key
from mcp_email_server.emailutil import strip_quoted


def test_normalize_subject():
    assert normalize_subject("RE: Fwd: Re: Q3 Roadmap  Review") == "q3 roadmap review"


def test_thread_key_prefers_root_reference():
    e = {"message_id": "<c>", "in_reply_to": "<b>", "references": ["<a>", "<b>"]}
    assert thread_key(e) == "<a>"
    assert thread_key({"message_id": "<x>"}) == "<x>"


def test_crossed_thresholds_most_urgent_first():
    now = datetime.now(timezone.utc)
    assert T.crossed_thresholds(now + timedelta(minutes=30), now) == ["1h", "3h", "24h"]
    assert T.crossed_thresholds(now - timedelta(minutes=1), now)[0] == "overdue"
    assert T.crossed_thresholds(now + timedelta(days=3), now) == []


def test_strip_quoted_removes_history():
    txt = "Sounds good.\n\nOn Mon, 1 Jan 2026, Bob wrote:\n> old stuff\n> more"
    assert strip_quoted(txt) == "Sounds good."


def test_heuristics_extracts_relative_deadline():
    v = heuristics.triage_one({"message_id": "<1>", "subject": "Deck", "snippet": "Please send the deck by tomorrow 9 AM."})
    assert v["actionable"] and v["deadline_iso"] and v["priority"] == "high"


def test_heuristics_ignores_thanks():
    v = heuristics.triage_one({"message_id": "<2>", "subject": "Re: Deck", "snippet": "Thanks, got it - talk soon!"})
    assert not v["actionable"]
