"""IMAP/SMTP mailbox. Credentials are read from the environment of THIS subprocess only."""
from __future__ import annotations

import imaplib
import smtplib
import socket
import ssl
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .emailutil import parse_message

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _imap_date(dt: datetime) -> str:
    return f"{dt.day:02d}-{_MONTHS[dt.month - 1]}-{dt.year}"


class ImapMailbox:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._conn: imaplib.IMAP4_SSL | None = None
        self._lock = threading.RLock()

    # ── connection management: one cached connection, transparent reconnect ──
    def _login(self):
        c = imaplib.IMAP4_SSL(self.cfg["imap_host"], int(self.cfg["imap_port"]), timeout=30)
        c.login(self.cfg["address"], self.cfg["password"])
        return c

    def _close(self):
        try:
            if self._conn:
                self._conn.logout()
        except Exception:
            pass
        self._conn = None

    def _run(self, fn):
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._conn is None:
                        self._conn = self._login()
                    return fn(self._conn)
                except (imaplib.IMAP4.abort, ConnectionError, OSError, ssl.SSLError, socket.timeout):
                    self._close()
                    if attempt == 2:
                        raise

    @staticmethod
    def _select(conn, folder: str):
        typ, _ = conn.select(_q(folder), readonly=True)
        if typ != "OK":
            raise ValueError(f"Cannot open folder '{folder}'")

    @staticmethod
    def _uid_search(conn, criteria: list[str], literal: bytes | None = None) -> list[int]:
        if literal is not None:
            conn.literal = literal
            typ, data = conn.uid("SEARCH", "CHARSET", "UTF-8", *criteria)
        else:
            typ, data = conn.uid("SEARCH", *criteria)
        if typ != "OK" or not data or not data[0]:
            return []
        return sorted(int(x) for x in data[0].split())

    @staticmethod
    def _fetch(conn, uid: int, full: bool) -> bytes | None:
        spec = "(BODY.PEEK[])" if full else "(BODY.PEEK[]<0.30000>)"
        typ, data = conn.uid("FETCH", str(uid), spec)
        if typ != "OK":
            return None
        for item in data:
            if isinstance(item, tuple):
                return item[1]
        return None

    # ── public API (mirrors MockMailbox) ──
    def max_uid(self, folder: str) -> int:
        def go(c):
            typ, data = c.status(_q(folder), "(UIDNEXT)")
            if typ != "OK":
                raise ValueError(f"Cannot open folder '{folder}'")
            import re
            m = re.search(rb"UIDNEXT (\d+)", data[0])
            return int(m.group(1)) - 1 if m else 0
        return self._run(go)

    def list_since(self, folder: str, since_uid: int, limit: int):
        def go(c):
            self._select(c, folder)
            all_new = [u for u in self._uid_search(c, [f"UID {since_uid + 1}:*"]) if u > since_uid]
            uids = all_new[:limit]
            out = []
            for u in uids:
                raw = self._fetch(c, u, False)
                if raw:
                    out.append(parse_message(raw, folder, u))
            return out, (uids[-1] if uids else since_uid), len(all_new) > len(uids)
        return self._run(go)

    def search(self, folders: list[str], text: str | None, from_addr: str | None,
               subject: str | None, since_days: int | None, limit: int) -> list[dict]:
        def go(c):
            results = []
            for folder in folders:
                self._select(c, folder)
                crit: list[str] = []
                if since_days:
                    crit += ["SINCE", _imap_date(datetime.now() - timedelta(days=since_days))]
                if from_addr:
                    crit += ["FROM", _q(from_addr)]
                literal = None
                if subject:
                    crit += ["SUBJECT", _q(subject)] if subject.isascii() else []
                if text:
                    if text.isascii():
                        for term in text.split()[:6]:
                            crit += ["TEXT", _q(term)]
                    else:
                        literal = text.encode("utf-8")
                        crit += ["TEXT"]
                if not crit:
                    crit = ["ALL"]
                uids = self._uid_search(c, crit, literal)[-limit:]
                for u in reversed(uids):
                    raw = self._fetch(c, u, False)
                    if raw:
                        results.append(parse_message(raw, folder, u))
            results.sort(key=lambda e: e["date"], reverse=True)
            return results[:limit]
        return self._run(go)

    def read(self, folder: str, uid: int) -> dict | None:
        def go(c):
            self._select(c, folder)
            raw = self._fetch(c, uid, True)
            return parse_message(raw, folder, uid, with_body=True) if raw else None
        return self._run(go)

    def _build(self, to: str, subject: str, body: str, in_reply_to: str | None, references: list[str] | None):
        m = EmailMessage()
        m["From"] = self.cfg["address"]
        m["To"] = to
        m["Subject"] = subject
        m["Date"] = formatdate(localtime=True)
        m["Message-ID"] = make_msgid()
        if in_reply_to:
            m["In-Reply-To"] = in_reply_to
            m["References"] = " ".join((references or []) + [in_reply_to])
        m.set_content(body)
        return m

    def create_draft(self, to, subject, body, in_reply_to=None, references=None) -> str:
        msg = self._build(to, subject, body, in_reply_to, references)

        def go(c):
            typ, _ = c.append(_q(self.cfg["drafts"]), "\\Draft", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK":
                raise RuntimeError("Could not save draft")
            return msg["Message-ID"]
        return self._run(go)

    def send(self, to, subject, body, in_reply_to=None, references=None) -> str:
        msg = self._build(to, subject, body, in_reply_to, references)
        host, port = self.cfg["smtp_host"], int(self.cfg["smtp_port"])
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30) as s:
                s.login(self.cfg["address"], self.cfg["password"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as s:
                s.starttls()
                s.login(self.cfg["address"], self.cfg["password"])
                s.send_message(msg)
        return msg["Message-ID"]
