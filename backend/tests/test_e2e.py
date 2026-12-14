"""End-to-end, no LLM key: real MCP subprocess + poller + pipeline (heuristic mode) + WebSocket.
Proves: proactive alert with no user prompt, related-email linking, dismiss/done handling, no duplicate alerts,
and the approval gate on sending."""
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app


def snap(client):
    with client.websocket_connect("/ws") as ws:
        return ws.receive_json()


def wait_for(client, pred, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        s = snap(client)
        if pred(s):
            return s
        time.sleep(1)
    raise AssertionError("condition not met in time")


def alerts(s):
    return [m for m in s["messages"] if m["kind"] == "alert"]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        wait_for(c, lambda s: s["status"]["mcp"], 30)
        time.sleep(3)  # let the poller baseline the cursors
        yield c


def test_full_flow(client):
    assert alerts(snap(client)) == []  # seed mail must NOT trigger alerts

    client.post("/api/dev/inject-email", json={
        "subject": "Re: Q3 roadmap review",
        "body": "Quick change: review moved to tomorrow 11 AM. Please send me the deck by tomorrow 9 AM."})
    s = wait_for(client, lambda s: len(alerts(s)) == 1)
    a = alerts(s)[0]
    assert a["payload"]["variant"] == "new"
    task = s["tasks"][0]
    assert task["due_at"] and task["priority"] == "high"

    # same ask again → must not create a duplicate alert / task
    client.post("/api/dev/inject-email", json={
        "subject": "Re: Q3 roadmap review", "body": "Please send me the deck by tomorrow 9 AM."})
    time.sleep(4)
    s = snap(client)
    assert len(s["tasks"]) == 1 and len(alerts(s)) == 1

    # user completes it from the UI → closed, note recorded, no more reminders
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "task_action", "task_id": task["id"], "action": "done"})
    s = wait_for(client, lambda s: s["tasks"] == [] and any(m["kind"] == "note" for m in s["messages"]))

    # a thank-you after completion must stay silent
    client.post("/api/dev/inject-email", json={"subject": "Re: Q3 roadmap review", "body": "Thanks, got it!"})
    time.sleep(4)
    s = snap(client)
    assert s["tasks"] == [] and len(alerts(s)) == 1


def test_approval_gate_blocks_double_send(client):
    import asyncio
    from app import drafts
    svc = app.state.svc

    async def go():
        d = await drafts.prepare(svc, "priya.nair@northwind.example", "Re: Q3 roadmap review", "Deck attached.")
        assert d["status"] == "pending"          # preparing never sends
        await asyncio.gather(drafts.approve(svc, d["id"]), drafts.approve(svc, d["id"]))
        return await svc.db.one("SELECT status FROM drafts WHERE id=?", (d["id"],))

    loop = client.portal  # run on the app's event loop
    res = loop.call(go)
    assert res["status"] == "sent"
    sent = svc.mcp  # sent copy must exist exactly once
    out = loop.call(sent.call, "search_emails", {"query": "Deck attached", "folder": "SENT"})
    assert len(out["emails"]) == 1
