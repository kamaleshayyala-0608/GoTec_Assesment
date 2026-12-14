"""MCP email server (stdio). The assistant backend talks to email ONLY through these tools.

Run standalone to inspect:  python -m mcp_email_server.server
stdout is reserved for the MCP protocol – never print() here; log to stderr.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

from mcp.server.fastmcp import FastMCP

from .imap_backend import ImapMailbox
from .mock_backend import MockMailbox

logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="[mcp-email] %(message)s")
log = logging.getLogger("mcp-email")

BACKEND = os.getenv("EMAIL_BACKEND", "mock").lower()
ME = os.getenv("EMAIL_ADDRESS", "me@example.com")

if BACKEND == "imap":
    FOLDERS = {
        "INBOX": os.getenv("INBOX_FOLDER", "INBOX"),
        "SENT": os.getenv("SENT_FOLDER", "[Gmail]/Sent Mail"),
        "DRAFTS": os.getenv("DRAFTS_FOLDER", "[Gmail]/Drafts"),
    }
    box = ImapMailbox({
        "imap_host": os.getenv("IMAP_HOST", "imap.gmail.com"), "imap_port": os.getenv("IMAP_PORT", "993"),
        "smtp_host": os.getenv("SMTP_HOST", "smtp.gmail.com"), "smtp_port": os.getenv("SMTP_PORT", "465"),
        "address": ME, "password": os.getenv("EMAIL_APP_PASSWORD", ""), "drafts": FOLDERS["DRAFTS"],
    })
else:
    FOLDERS = {"INBOX": "INBOX", "SENT": "Sent", "DRAFTS": "Drafts"}
    box = MockMailbox(os.getenv("MOCK_MAILBOX_PATH", "mock_mailbox.json"), ME)

mcp = FastMCP("email")


def _folder(name: str) -> str:
    return FOLDERS.get(name.upper(), name)


def _folders(name: str) -> list[str]:
    return [FOLDERS["INBOX"], FOLDERS["SENT"]] if name.upper() in ("ANY", "ALL") else [_folder(name)]


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


@mcp.tool()
async def get_max_uid(folder: str = "INBOX") -> str:
    """Return the highest message UID in a folder (INBOX, SENT or DRAFTS). Used to start monitoring from 'now'."""
    return _j({"max_uid": await asyncio.to_thread(box.max_uid, _folder(folder))})


@mcp.tool()
async def list_recent_emails(folder: str = "INBOX", since_uid: int = 0, limit: int = 20) -> str:
    """List emails with UID greater than since_uid, oldest first, as compact summaries (no full bodies).
    Returns {emails, next_cursor, has_more}."""
    limit = max(1, min(limit, 50))
    emails, nxt, more = await asyncio.to_thread(box.list_since, _folder(folder), since_uid, limit)
    return _j({"emails": emails, "next_cursor": nxt, "has_more": more})


@mcp.tool()
async def search_emails(query: str = "", from_addr: str = "", since_days: int = 0,
                        folder: str = "ANY", limit: int = 8) -> str:
    """Search emails by free-text keywords (all words must match), optional sender and recency.
    folder: INBOX, SENT or ANY (inbox + sent). Returns newest-first summaries with snippets."""
    res = await asyncio.to_thread(box.search, _folders(folder), query or None, from_addr or None, None,
                                  since_days or None, max(1, min(limit, 20)))
    return _j({"emails": res})


@mcp.tool()
async def get_thread(subject: str, limit: int = 8) -> str:
    """Return the conversation for a subject (ignores Re:/Fwd: prefixes) across INBOX and SENT, oldest first."""
    res = await asyncio.to_thread(box.search, [FOLDERS["INBOX"], FOLDERS["SENT"]], None, None, subject, None,
                                  max(1, min(limit, 20)))
    res.sort(key=lambda e: e["date"])
    return _j({"emails": res})


@mcp.tool()
async def read_email(uid: int, folder: str = "INBOX") -> str:
    """Read one email in full (plain-text body, quoted history stripped) by UID."""
    e = await asyncio.to_thread(box.read, _folder(folder), uid)
    if not e:
        raise ValueError(f"No email with uid {uid} in {folder}")
    return _j(e)


@mcp.tool()
async def create_draft(to: str, subject: str, body: str, in_reply_to: str = "") -> str:
    """Save a draft in the mailbox's Drafts folder. Does NOT send anything."""
    mid = await asyncio.to_thread(box.create_draft, to, subject, body, in_reply_to or None, None)
    return _j({"ok": True, "message_id": mid})


@mcp.tool()
async def send_email(to: str, subject: str, body: str, in_reply_to: str = "") -> str:
    """Send an email. The assistant backend only calls this after the user explicitly approves the draft in the UI."""
    log.info("send_email → %s (%s)", to, subject)
    mid = await asyncio.to_thread(box.send, to, subject, body, in_reply_to or None, None)
    return _j({"ok": True, "message_id": mid})


if __name__ == "__main__":
    log.info("starting (%s backend)", BACKEND)
    mcp.run(transport="stdio")
