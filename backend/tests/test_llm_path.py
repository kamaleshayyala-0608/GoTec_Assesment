"""Exercises the LLM-driven code path (triage → related threads via MCP → enrichment → alert)
with a stubbed model, so the structured-output handling is verified without an API key."""
import asyncio
import re
import tempfile
from pathlib import Path

from app.config import settings
from app.db import DB
from app.services import Services
from mcp_email_server.mock_backend import MockMailbox


class FakeLLM:
    available = True
    last_error = None
    stats = {}
    calls = []

    async def forced_tool(self, purpose, model, system, user, tool, max_tokens=0):
        self.calls.append(purpose)
        if tool["name"] == "record_triage":
            ids = re.findall(r'"id": "(e\d+)"', user)
            return {"results": [{"id": i, "actionable": True, "kind": "deadline", "title": "Send Q3 deck",
                                 "deadline_iso": "2099-01-01T09:00:00+00:00", "requires_reply": True,
                                 "priority": "high", "reason": "deadline"} for i in ids]}
        rel = re.findall(r'"message_id": "([^"]+)"', user)
        return {"title": "Send Q3 deck to Priya", "summary": "Deck due.", "action": "Send deck",
                "due_iso": "2099-01-01T09:00:00+00:00", "priority": "high", "requires_reply": True,
                "related_message_ids": rel[:2], "insight": "Pricing sheet already received.", "is_update": False,
                "alert_text": "**Send Q3 deck** by tomorrow 9 AM. Priya already sent the pricing sheet."}


def test_llm_pipeline_creates_enriched_alert():
    async def go():
        svc = Services()
        svc.db = DB(Path(tempfile.mkdtemp()) / "t.db")
        svc.llm = FakeLLM()
        await svc.start()
        try:
            box = MockMailbox(settings.mock_mailbox_path, settings.email_address)
            box.inject("Priya Nair", "priya.nair@northwind.example", "Re: Q3 roadmap review", "Send the deck by tomorrow 9 AM please.")
            res = await svc.mcp.call("list_recent_emails", {"folder": "INBOX", "since_uid": 0, "limit": 50})
            newest = res["emails"][-1]
            await svc.pipeline.ingest([newest])
            await svc.pipeline.ingest([newest])  # idempotent: second ingest does nothing
            return (await svc.db.all("SELECT * FROM tasks"), await svc.db.all("SELECT * FROM messages WHERE kind='alert'"), svc.llm.calls)
        finally:
            await svc.stop()

    tasks, alerts, calls = asyncio.run(go())
    assert len(tasks) == 1 and len(alerts) == 1
    assert calls == ["triage", "enrich"]                      # exactly one cheap + one big call
    assert "pricing sheet" in alerts[0]["content"]
    assert tasks[0]["related"] != "[]"                        # connected related emails
