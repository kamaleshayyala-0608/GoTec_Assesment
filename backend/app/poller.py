"""Background inbox monitor. Polls through MCP with *no LLM calls*; the pipeline only wakes the LLM
when genuinely new mail shows up."""
from __future__ import annotations

import asyncio
import logging

from .config import settings
from .mcp_client import MCPToolError, MCPUnavailable
from .util import now_utc, parse_iso

log = logging.getLogger("poller")
FOLDERS = ["INBOX", "SENT"]


class Poller:
    def __init__(self, svc):
        self.svc = svc
        self._fails: dict[tuple[str, int], int] = {}

    async def run(self):
        log.info("poller started (every %ss, backfill=%sh)", settings.poll_interval, settings.backfill_hours)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("poll tick failed")
            await asyncio.sleep(settings.poll_interval)

    async def tick(self):
        svc = self.svc
        await svc.push_status()
        if not svc.mcp.ready.is_set():
            return
        for folder in FOLDERS:
            key = f"cursor:{folder}"
            cur = await svc.db.kv_get(key)
            try:
                if cur is None:  # first run: start monitoring from "now" (or backfill window)
                    r = await svc.mcp.call("get_max_uid", {"folder": folder}, retries=1)
                    await svc.db.kv_set(key, 0 if settings.backfill_hours else r["max_uid"])
                    continue
                res = await svc.mcp.call("list_recent_emails", {"folder": folder, "since_uid": int(cur), "limit": 20}, retries=1)
            except (MCPUnavailable, MCPToolError) as e:
                log.warning("poll %s failed: %s", folder, e)
                continue

            emails = res.get("emails", [])
            if settings.backfill_hours and emails:
                cutoff = now_utc().timestamp() - settings.backfill_hours * 3600
                old = [e for e in emails if (parse_iso(e["date"]) or now_utc()).timestamp() < cutoff]
                for e in old:
                    await svc.pipeline.mark(e, "skipped_old")
                emails = [e for e in emails if e not in old]
            if emails:
                log.info("%d new email(s) in %s", len(emails), folder)
                try:
                    await svc.pipeline.ingest(emails)
                except Exception:  # noqa: BLE001
                    n = self._fails[(folder, int(cur))] = self._fails.get((folder, int(cur)), 0) + 1
                    log.exception("ingest failed (attempt %d)", n)
                    if n < 3:
                        continue  # retry next tick; after 3 failures skip the poison batch
            await svc.db.kv_set(key, res.get("next_cursor", cur))
