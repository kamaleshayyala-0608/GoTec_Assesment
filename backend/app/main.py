from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import chatlog, drafts, tasks as T
from .config import ROOT, settings
from .services import Services

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
log = logging.getLogger("main")
_bg: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    svc = Services()
    await svc.start()
    app.state.svc = svc
    runners = [asyncio.create_task(svc.poller.run(), name="poller"), asyncio.create_task(svc.reminders.run(), name="reminders")]
    log.info("Herald ready · email=%s · llm=%s", settings.email_backend, "on" if svc.llm.available else "heuristic-mode")
    yield
    for t in runners:
        t.cancel()
    await asyncio.gather(*runners, return_exceptions=True)
    await svc.stop()


app = FastAPI(title="Herald – proactive email assistant", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


def svc_() -> Services:
    return app.state.svc


@app.get("/api/health")
async def health():
    return {"ok": True, **svc_().status()}


@app.get("/api/stats")
async def stats():
    """Token / call accounting per purpose – evidence for the efficiency design."""
    s = svc_()
    return {"llm_usage": s.llm.stats, "clients": s.hub.connected,
            "processed": await s.db.one("SELECT COUNT(*) AS n FROM processed"),
            "verdicts": await s.db.all("SELECT verdict, COUNT(*) AS n FROM processed GROUP BY verdict")}


class Inject(BaseModel):
    from_name: str = "Priya Nair"
    from_addr: str = "priya.nair@northwind.example"
    subject: str
    body: str
    automated: bool = False


@app.post("/api/dev/inject-email")
async def inject(p: Inject):
    """Demo helper (mock backend only): simulate a new email arriving."""
    if settings.email_backend != "mock":
        raise HTTPException(400, "Only available with EMAIL_BACKEND=mock")
    from mcp_email_server.mock_backend import MockMailbox
    box = MockMailbox(settings.mock_mailbox_path, settings.email_address)
    return await asyncio.to_thread(box.inject, p.from_name, p.from_addr, p.subject, p.body, "INBOX", None, p.automated)


async def snapshot(s: Services) -> dict:
    return {"type": "snapshot", "messages": await chatlog.recent(s.db, 200),
            "tasks": [T.public(t) for t in await T.list_open(s.db)], "status": s.status(), "user": settings.user_name}


async def handle(s: Services, data: dict):
    t = data.get("type")
    try:
        if t == "user_message":
            await s.agent.handle_user_message(str(data.get("text", "")))
        elif t == "task_action":
            await s.user_task_action(int(data["task_id"]), data["action"], data.get("hours"))
        elif t == "draft_reply":  # button on an alert → goes through the agent so it can read related mail
            tid = int(data["task_id"])
            task = await T.get(s.db, tid)
            if task:
                async with s.agent.lock:
                    await s.say("user", "text", f"Draft a reply for task #{tid}: {task['title']}")
                    await s.agent.respond()
        elif t == "approve_draft":
            await drafts.approve(s, int(data["draft_id"]), data.get("edits"))
        elif t == "discard_draft":
            await drafts.discard(s, int(data["draft_id"]))
    except Exception as e:  # noqa: BLE001
        log.exception("ws handler failed")
        await s.hub.broadcast({"type": "error", "text": f"{type(e).__name__}: {e}"[:200]})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    s = svc_()
    await s.hub.connect(ws)
    try:
        await s.hub.send(ws, await snapshot(s))
        while True:
            data = await ws.receive_json()
            if data.get("type") == "ping":
                continue
            task = asyncio.create_task(handle(s, data))
            _bg.add(task)
            task.add_done_callback(_bg.discard)
    except WebSocketDisconnect:
        pass
    finally:
        s.hub.disconnect(ws)


# Serve the production build of the React app if present (npm run build)
_dist = ROOT / "frontend" / "dist"
if _dist.exists():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        f = _dist / path
        return FileResponse(f if path and f.is_file() else _dist / "index.html")
