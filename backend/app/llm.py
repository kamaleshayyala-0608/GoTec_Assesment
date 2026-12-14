"""Thin wrapper around the Anthropic API with usage accounting and structured (forced tool) outputs."""
from __future__ import annotations

import logging
from collections import defaultdict

from anthropic import AsyncAnthropic

from .config import settings

log = logging.getLogger("llm")


class LLMError(Exception):
    pass


TRIAGE_TOOL = {
    "name": "record_triage",
    "description": "Record one triage verdict per email.",
    "input_schema": {
        "type": "object",
        "properties": {"results": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "actionable": {"type": "boolean", "description": "Does this need the user's attention/action?"},
                "kind": {"type": "string", "enum": ["deadline", "request", "approval", "payment", "meeting", "follow_up", "info"]},
                "title": {"type": "string", "description": "Imperative task title, max 80 chars"},
                "deadline_iso": {"type": ["string", "null"], "description": "ISO-8601 with UTC offset, or null"},
                "requires_reply": {"type": "boolean"},
                "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                "reason": {"type": "string", "description": "<= 15 words"},
            },
            "required": ["id", "actionable"],
        }}},
        "required": ["results"],
    },
}

ENRICH_TOOL = {
    "name": "record_task",
    "description": "Record the consolidated task for this email, using related emails for context.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Imperative, <= 80 chars"},
            "summary": {"type": "string", "description": "1-2 sentences: what is being asked and by whom"},
            "action": {"type": "string", "description": "The concrete next step for the user"},
            "due_iso": {"type": ["string", "null"], "description": "ISO-8601 with UTC offset, or null"},
            "priority": {"type": "string", "enum": ["high", "medium", "low"]},
            "requires_reply": {"type": "boolean"},
            "related_message_ids": {"type": "array", "items": {"type": "string"},
                                    "description": "message_ids of related emails that actually matter here"},
            "insight": {"type": "string",
                        "description": "Connections across emails: conflicts, earlier commitments, attachments already received. Empty if none."},
            "is_update": {"type": "boolean", "description": "True if this materially changes an existing open task (new deadline/scope)"},
            "alert_text": {"type": "string",
                           "description": "Message shown to the user, <= 60 words, markdown ok (bold the key item). Mention the deadline, one connected fact from related emails if any, and offer the next step."},
        },
        "required": ["title", "summary", "action", "priority", "alert_text"],
    },
}


class LLM:
    def __init__(self):
        self.client = (AsyncAnthropic(api_key=settings.anthropic_api_key, max_retries=3, timeout=60.0)
                       if settings.anthropic_api_key else None)
        self.stats: dict[str, dict] = defaultdict(lambda: {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0})
        self.last_error: str | None = None

    @property
    def available(self) -> bool:
        return self.client is not None

    def track(self, purpose: str, usage) -> None:
        s = self.stats[purpose]
        s["calls"] += 1
        s["input"] += getattr(usage, "input_tokens", 0) or 0
        s["output"] += getattr(usage, "output_tokens", 0) or 0
        s["cache_read"] += getattr(usage, "cache_read_input_tokens", 0) or 0
        s["cache_write"] += getattr(usage, "cache_creation_input_tokens", 0) or 0

    async def forced_tool(self, purpose: str, model: str, system: str, user: str, tool: dict, max_tokens: int = 1500) -> dict:
        if not self.client:
            raise LLMError("LLM not configured")
        try:
            resp = await self.client.messages.create(
                model=model, max_tokens=max_tokens, system=system, tools=[tool],
                tool_choice={"type": "tool", "name": tool["name"]},
                messages=[{"role": "user", "content": user}])
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"[:200]
            raise LLMError(self.last_error) from e
        self.track(purpose, resp.usage)
        for b in resp.content:
            if b.type == "tool_use":
                self.last_error = None
                return b.input
        raise LLMError("no structured output")

    async def text(self, purpose: str, model: str, system: str, user: str, max_tokens: int = 700) -> str:
        if not self.client:
            raise LLMError("LLM not configured")
        try:
            resp = await self.client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                                     messages=[{"role": "user", "content": user}])
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"[:200]
            raise LLMError(self.last_error) from e
        self.track(purpose, resp.usage)
        return "".join(b.text for b in resp.content if b.type == "text").strip()
