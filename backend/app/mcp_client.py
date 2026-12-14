"""Resilient MCP client.

A supervisor task owns the stdio subprocess + ClientSession for its whole life. If the server
dies or a call fails, the session is torn down and re-created with exponential back-off, while
callers get bounded retries and a clear MCPUnavailable error instead of hanging."""
from __future__ import annotations

import asyncio
import json
import logging
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import BACKEND_DIR, settings

log = logging.getLogger("mcp")


class MCPUnavailable(Exception):
    pass


class MCPToolError(Exception):
    """The tool ran but reported an error (bad args, folder missing…). Not retried."""


class MCPEmailClient:
    def __init__(self, on_state_change=None):
        self.ready = asyncio.Event()
        self._reset = asyncio.Event()
        self._stop = False
        self._session: ClientSession | None = None
        self._task: asyncio.Task | None = None
        self.tools: list[dict] = []
        self.last_error: str | None = None
        self.on_state_change = on_state_change

    # ── lifecycle ──
    async def start(self, wait: float = 20.0):
        self._task = asyncio.create_task(self._supervise(), name="mcp-supervisor")
        try:
            await asyncio.wait_for(self.ready.wait(), wait)
        except asyncio.TimeoutError:
            log.warning("MCP server not ready after %.0fs – continuing, will keep retrying", wait)

    async def stop(self):
        self._stop = True
        self._reset.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, 5)
            except Exception:
                self._task.cancel()

    async def _notify(self):
        if self.on_state_change:
            try:
                await self.on_state_change()
            except Exception:
                log.exception("state-change callback failed")

    async def _supervise(self):
        backoff = 1.0
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_email_server.server"],
            env=settings.mcp_env(),
            cwd=str(BACKEND_DIR),
        )
        while not self._stop:
            try:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        listed = await session.list_tools()
                        self.tools = [{"name": t.name, "description": t.description or "",
                                       "input_schema": t.inputSchema} for t in listed.tools]
                        self._session = session
                        self.last_error = None
                        self.ready.set()
                        backoff = 1.0
                        log.info("MCP email server connected (%d tools)", len(self.tools))
                        await self._notify()
                        await self._reset.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                log.warning("MCP session error: %s", self.last_error)
            finally:
                was_ready = self.ready.is_set()
                self._session = None
                self.ready.clear()
                self._reset.clear()
                if was_ready:
                    await self._notify()
            if self._stop:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    # ── calls ──
    async def call(self, name: str, args: dict | None = None, *, retries: int = 2, timeout: float = 40.0):
        """Call a tool and return parsed JSON. Retries transport failures with back-off."""
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                await asyncio.wait_for(self.ready.wait(), timeout=10)
                session = self._session
                if session is None:
                    raise MCPUnavailable("MCP session not available")
                res = await asyncio.wait_for(session.call_tool(name, args or {}), timeout=timeout)
            except MCPUnavailable as e:
                last = e
            except asyncio.TimeoutError as e:
                last = MCPUnavailable(f"MCP call '{name}' timed out")
                self._reset.set()
            except Exception as e:  # transport / process failure
                last = MCPUnavailable(f"{type(e).__name__}: {e}")
                self._reset.set()
            else:
                text = "".join(getattr(c, "text", "") for c in res.content)
                if res.isError:
                    raise MCPToolError(text[:500] or "tool error")
                try:
                    return json.loads(text) if text else {}
                except json.JSONDecodeError:
                    return {"text": text}
            if attempt < retries:
                await asyncio.sleep(min(2 ** attempt, 5))
        self.last_error = str(last)[:300]
        raise MCPUnavailable(str(last))

    def llm_tools(self, allow: set[str]) -> list[dict]:
        """Subset of MCP tools exposed to the chat model (send_email / create_draft are NOT among them)."""
        return [t for t in self.tools if t["name"] in allow]
