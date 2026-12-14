"""Shared service container: DB, MCP, LLM, hub + the small helpers every component needs."""
from __future__ import annotations

import logging

from . import chatlog, tasks as T
from .config import settings
from .db import DB
from .hub import Hub
from .llm import LLM
from .mcp_client import MCPEmailClient
from .util import now_utc, parse_iso

log = logging.getLogger("svc")


class Services:
    def __init__(self):
        self.db = DB(settings.db_path)
        self.hub = Hub()
        self.llm = LLM()
        self.mcp = MCPEmailClient(on_state_change=self.push_status)
        self._last_status: dict | None = None
        # wired in start()
        self.pipeline = self.agent = self.poller = self.reminders = None

    async def start(self):
        from .agent import Agent
        from .pipeline import Pipeline
        from .poller import Poller
        from .reminders import Reminders
        await self.db.connect()
        self.pipeline, self.agent = Pipeline(self), Agent(self)
        self.poller, self.reminders = Poller(self), Reminders(self)
        await self.mcp.start()

    async def stop(self):
        await self.mcp.stop()
        await self.db.close()

    # ── status ──
    def status(self) -> dict:
        return {
            "mcp": self.mcp.ready.is_set(), "mcp_error": self.mcp.last_error,
            "llm": self.llm.available, "llm_error": self.llm.last_error,
            "backend": settings.email_backend, "mock": settings.email_backend == "mock",
            "account": settings.email_address if settings.email_backend == "imap" else "demo mailbox",
        }

    async def push_status(self):
        st = self.status()
        if st != self._last_status:
            self._last_status = st
            await self.hub.broadcast({"type": "status", "status": st})

    # ── chat + task helpers ──
    async def say(self, role: str, kind: str, content: str, payload: dict | None = None) -> dict:
        msg = await chatlog.add(self.db, role, kind, content, payload)
        await self.hub.broadcast({"type": "message", "message": msg})
        return msg

    async def push_tasks(self):
        open_tasks = await T.list_open(self.db)
        await self.hub.broadcast({"type": "tasks", "tasks": [T.public(t) for t in open_tasks]})

    async def alert(self, variant: str, task: dict, text: str) -> dict:
        """Proactive message: stored in the transcript (so the LLM remembers it) and pushed live."""
        msg = await self.say("assistant", "alert", text, {"variant": variant, "task_id": task["id"], "task": T.public(task)})
        await self.push_tasks()
        return msg

    async def close_task(self, task_id: int, status: str, reason: str) -> dict | None:
        t = await T.close(self.db, task_id, status, reason)
        await self.push_tasks()
        return t

    async def user_task_action(self, task_id: int, action: str, hours: float | None = None) -> dict | None:
        """Direct UI action – no LLM call. Leaves a note in the transcript so the model stays in sync."""
        t = await T.get(self.db, task_id)
        if not t:
            return None
        if action == "done":
            t = await self.close_task(task_id, "done", "Marked done by user")
            note = f"I marked task #{task_id} “{t['title']}” as done."
        elif action == "dismiss":
            t = await self.close_task(task_id, "dismissed", "Dismissed by user")
            note = f"I dismissed task #{task_id} “{t['title']}” – no need to remind me again."
        elif action == "snooze":
            h = hours or 1
            until = now_utc().timestamp() + h * 3600
            from datetime import datetime, timezone
            until_iso = datetime.fromtimestamp(until, timezone.utc).isoformat(timespec="seconds")
            t = await T.update(self.db, task_id, status="snoozed", snooze_until=until_iso)
            await self.push_tasks()
            note = f"I snoozed task #{task_id} “{t['title']}” for {h:g} hour(s)."
        elif action == "reopen":
            t = await T.update(self.db, task_id, status="open", close_reason=None, closed_at=None, snooze_until=None)
            await self.push_tasks()
            note = f"I reopened task #{task_id} “{t['title']}”."
        else:
            return t
        await self.say("user", "note", note, {"task_id": task_id, "action": action})
        return t
