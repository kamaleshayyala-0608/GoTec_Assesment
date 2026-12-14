from __future__ import annotations

import logging

from fastapi import WebSocket

log = logging.getLogger("hub")


class Hub:
    """Fan-out of server-pushed events to every connected browser tab."""

    def __init__(self):
        self.clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket):
        self.clients.discard(ws)

    @property
    def connected(self) -> int:
        return len(self.clients)

    async def send(self, ws: WebSocket, payload: dict):
        await ws.send_json(payload)

    async def broadcast(self, payload: dict):
        for ws in list(self.clients):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(ws)
