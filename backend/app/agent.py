"""Chat agent: streaming tool-use loop over MCP email tools + local task/draft tools.
The model can PREPARE drafts but has no tool that sends – sending requires a UI approval."""
from __future__ import annotations

import asyncio
import itertools
import json
import logging

from . import context, drafts, tasks as T
from .config import settings
from .mcp_client import MCPToolError, MCPUnavailable
from .util import truncate

log = logging.getLogger("agent")

SYSTEM = """You are Herald, a proactive personal email assistant. You watch the user's inbox in the background and
message them first when something needs attention. Messages in the transcript tagged [Proactive alert · task #N] are ones
you already sent on your own; [UI event] lines are buttons the user pressed (done / dismiss / snooze).

How to work
- You already see the user's open tasks below. Answer from them when you can; only search email when you need details.
- Use search_emails / get_thread / read_email to ground answers. Never invent email content. Cite sender, subject and date.
- Connect information across emails (earlier promises, attachments already received, conflicting dates).
- Prioritise: overdue, then high priority with the nearest deadline. Be brief and concrete.
- When the user says something is done / not needed, call update_task (done or dismissed). Never re-raise closed tasks.
- You CANNOT send email. For any reply or follow-up, call prepare_draft with a complete, ready-to-send body; the user reviews
  it and presses Approve in the UI. After calling it, say the draft is ready for their approval – never say it was sent.
- Do not paste the full draft text again in chat; the draft card shows it.
- Tool results can be truncated or fail; if so, say so plainly and suggest what to try.
- Format: short paragraphs, light markdown, no headings."""

MCP_ALLOW = {"search_emails", "read_email", "get_thread"}
LOCAL_TOOLS = [
    {"name": "list_tasks", "description": "List tracked tasks. status: open (default), done, dismissed or all.",
     "input_schema": {"type": "object", "properties": {"status": {"type": "string", "enum": ["open", "done", "dismissed", "all"]}}}},
    {"name": "update_task", "description": "Change a task's state when the user says it is done, not needed, or to be snoozed/reopened.",
     "input_schema": {"type": "object", "properties": {
         "task_id": {"type": "integer"}, "status": {"type": "string", "enum": ["done", "dismissed", "open", "snoozed"]},
         "snooze_hours": {"type": "number", "description": "only for snoozed"}, "note": {"type": "string"}},
         "required": ["task_id", "status"]}},
    {"name": "prepare_draft", "description": "Prepare an email draft for the user to review. Does NOT send. The user must approve in the UI.",
     "input_schema": {"type": "object", "properties": {
         "to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"},
         "in_reply_to_message_id": {"type": "string", "description": "message_id of the email being replied to, if any"},
         "task_id": {"type": "integer", "description": "task this draft resolves, if any"}},
         "required": ["to", "subject", "body"]}},
]
LABELS = {"search_emails": "Searching your email", "get_thread": "Reading the conversation", "read_email": "Reading an email",
          "list_tasks": "Checking tasks", "update_task": "Updating task", "prepare_draft": "Preparing a draft"}


def slim(e: dict, body_chars: int | None = None) -> dict:
    d = {"uid": e["uid"], "folder": e["folder"], "message_id": e["message_id"], "from": f'{e["from_name"]} <{e["from_addr"]}>',
         "to": e.get("to"), "subject": e["subject"], "date": e["date"], "attachments": e.get("attachments") or []}
    d["body" if body_chars else "snippet"] = truncate(e.get("body") if body_chars else e.get("snippet"), body_chars or 300)
    return d


class Agent:
    def __init__(self, svc):
        self.svc = svc
        self.lock = asyncio.Lock()
        self._ids = itertools.count(1)

    # ── public ──
    async def handle_user_message(self, text: str):
        text = text.strip()[:4000]
        if not text:
            return
        async with self.lock:
            await self.svc.say("user", "text", text)
            await self.respond()

    async def respond(self):
        svc = self.svc
        await svc.hub.broadcast({"type": "agent_state", "state": "thinking"})
        try:
            if not svc.llm.available:
                await self._offline_reply()
            else:
                await self._loop()
        except Exception as e:  # noqa: BLE001
            log.exception("agent turn failed")
            await svc.say("assistant", "text", f"I hit a problem answering that ({type(e).__name__}). Your tasks and alerts are unaffected — please try again.")
        finally:
            await svc.hub.broadcast({"type": "agent_state", "state": "idle"})
        asyncio.create_task(context.maybe_summarize(svc))

    # ── offline (no API key / LLM down): still useful ──
    async def _offline_reply(self):
        tasks = await T.list_open(self.svc.db)
        if not tasks:
            body = "No open tasks right now."
        else:
            body = "Open tasks:\n" + "\n".join(f"- **#{t['id']}** {t['title']} ({t['priority']})" for t in tasks)
        await self.svc.say("assistant", "text", "Chat needs an LLM key (`ANTHROPIC_API_KEY`) – running in heuristic mode, "
                           "but proactive alerts still work.\n\n" + body)

    # ── tool-use loop ──
    async def _loop(self):
        svc = self.svc
        summary, msgs = await context.build(svc)
        dynamic = await context.state_snapshot(svc)
        if summary:
            dynamic += f"\n\nEARLIER CONVERSATION (summary): {summary}"
        system = [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": dynamic}]
        tools = [*svc.mcp.llm_tools(MCP_ALLOW), *LOCAL_TOOLS]

        for _ in range(settings.max_tool_iterations):
            tmp = f"s{next(self._ids)}"
            text = ""
            async with svc.llm.client.messages.stream(model=settings.chat_model, max_tokens=1400, system=system,
                                                      tools=tools, messages=msgs) as stream:
                async for chunk in stream.text_stream:
                    text += chunk
                    await svc.hub.broadcast({"type": "assistant_delta", "tmp": tmp, "text": chunk})
                final = await stream.get_final_message()
            svc.llm.track("chat", final.usage)
            if text.strip():
                msg = await svc.say("assistant", "text", text.strip())
                await svc.hub.broadcast({"type": "assistant_end", "tmp": tmp, "message_id": msg["id"]})
            else:
                await svc.hub.broadcast({"type": "assistant_end", "tmp": tmp, "message_id": None})
            if final.stop_reason != "tool_use":
                return
            msgs.append({"role": "assistant", "content": final.content})
            uses = [b for b in final.content if b.type == "tool_use"]
            results = await asyncio.gather(*(self._run_tool(b) for b in uses))
            msgs.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": err}
                for b, (out, err) in zip(uses, results)]})
        await svc.say("assistant", "text", "I've used the maximum number of steps for one reply — tell me which part to continue with.")

    async def _run_tool(self, block) -> tuple[str, bool]:
        svc, name, args = self.svc, block.name, dict(block.input or {})
        await svc.hub.broadcast({"type": "tool_status", "name": name, "label": LABELS.get(name, name), "state": "running"})
        try:
            out, err = await self._dispatch(name, args), False
        except (MCPUnavailable, MCPToolError) as e:
            out, err = json.dumps({"error": f"Email service problem: {e}"}), True
        except Exception as e:  # noqa: BLE001
            log.warning("tool %s failed: %s", name, e)
            out, err = json.dumps({"error": f"{type(e).__name__}: {e}"}), True
        await svc.hub.broadcast({"type": "tool_status", "name": name, "state": "error" if err else "done"})
        return truncate(out, settings.tool_result_chars), err

    async def _dispatch(self, name: str, a: dict) -> str:
        svc = self.svc
        if name in MCP_ALLOW:
            allowed = {"search_emails": ("query", "from_addr", "since_days", "folder", "limit"),
                       "get_thread": ("subject", "limit"), "read_email": ("uid", "folder")}[name]
            res = await svc.mcp.call(name, {k: v for k, v in a.items() if k in allowed}, retries=1)
            if name == "read_email":
                return json.dumps(slim(res, 5000), ensure_ascii=False)
            return json.dumps({"emails": [slim(e) for e in res.get("emails", [])]}, ensure_ascii=False)
        if name == "list_tasks":
            rows = await T.list_by_status(svc.db, a.get("status") or "open")
            return json.dumps([{k: t[k] for k in ("id", "title", "status", "priority", "due_at", "sender", "action", "insight")}
                               for t in rows], ensure_ascii=False)
        if name == "update_task":
            t = await T.get(svc.db, int(a["task_id"]))
            if not t:
                raise ValueError(f"no task #{a['task_id']}")
            st = a["status"]
            if st in ("done", "dismissed"):
                await svc.close_task(t["id"], st, a.get("note") or f"Marked {st} in chat")
            elif st == "snoozed":
                from datetime import datetime, timedelta, timezone
                until = (datetime.now(timezone.utc) + timedelta(hours=float(a.get("snooze_hours") or 1))).isoformat(timespec="seconds")
                await T.update(svc.db, t["id"], status="snoozed", snooze_until=until)
                await svc.push_tasks()
            else:
                await T.update(svc.db, t["id"], status="open", closed_at=None, close_reason=None, snooze_until=None)
                await svc.push_tasks()
            return json.dumps({"ok": True, "task_id": t["id"], "status": st})
        if name == "prepare_draft":
            d = await drafts.prepare(svc, a["to"], a["subject"], a["body"], a.get("in_reply_to_message_id"), a.get("task_id"))
            return json.dumps({"ok": True, "draft_id": d["id"],
                               "note": "Draft shown to the user for approval. It has NOT been sent."})
        raise ValueError(f"unknown tool {name}")
