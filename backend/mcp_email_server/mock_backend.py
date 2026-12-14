"""File-backed demo mailbox so the whole system can be demonstrated with no credentials.
It behaves like the IMAP backend (UIDs per folder, threads via References, a Sent folder)."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .emailutil import strip_quoted

_LOCK = threading.RLock()
_SUBJ_RE = re.compile(r"^\s*((re|fwd?|fw)\s*:\s*)+", re.I)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", _SUBJ_RE.sub("", s or "")).strip().lower()


def _seed(me: str) -> list[dict]:
    now = datetime.now(timezone.utc)

    def t(**kw):
        return (now - timedelta(**kw)).isoformat(timespec="seconds")

    priya = ("Priya Nair", "priya.nair@northwind.example")
    return [
        dict(folder="INBOX", message_id="<seed-roadmap-1@northwind.example>", in_reply_to=None, references=[],
             from_name=priya[0], from_addr=priya[1], to=[me], date=t(days=2),
             subject="Q3 roadmap review",
             body=("Hi,\n\nFollowing up on our call. I'm locking the Q3 roadmap review for this Thursday at 4 PM with "
                   "the leadership team. Could you put together a short deck (5-6 slides) covering milestones and risks? "
                   "I'll send over the updated pricing sheet by Wednesday so you can include it.\n\nThanks,\nPriya")),
        dict(folder="Sent", message_id="<seed-roadmap-2@me.example>", in_reply_to="<seed-roadmap-1@northwind.example>",
             references=["<seed-roadmap-1@northwind.example>"], from_name="Me", from_addr=me, to=[priya[1]],
             date=t(days=2, hours=-1), subject="Re: Q3 roadmap review",
             body="Will do - I'll draft the deck and share it with you before Thursday."),
        dict(folder="INBOX", message_id="<seed-roadmap-3@northwind.example>", in_reply_to="<seed-roadmap-1@northwind.example>",
             references=["<seed-roadmap-1@northwind.example>"], from_name=priya[0], from_addr=priya[1], to=[me],
             date=t(days=1), subject="Re: Q3 roadmap review", attachments=["pricing_q3_v2.xlsx"],
             body=("Pricing sheet attached (pricing_q3_v2.xlsx). Note: leadership wants the risks slide to call out the "
                   "vendor migration.\n\nPriya")),
        dict(folder="INBOX", message_id="<seed-invoice-1@acme-finance.example>", in_reply_to=None, references=[],
             from_name="Rahul Mehta", from_addr="rahul.mehta@acme-finance.example", to=[me], date=t(days=3),
             subject="Vendor invoice INV-2041 approval",
             body=("Hi,\n\nInvoice INV-2041 (INR 1,84,000, CloudHost) is waiting for your approval in the finance tool. "
                   "Terms are net-15, so it needs sign-off before the 20th to avoid a late fee.\n\nRahul")),
        dict(folder="INBOX", message_id="<seed-digest-1@productdigest.example>", in_reply_to=None, references=[],
             from_name="Product Digest", from_addr="digest@productdigest.example", to=[me], date=t(days=1, hours=5),
             subject="This week in product: 10 launches worth your time", is_automated=True,
             body="Your weekly roundup of product launches. Unsubscribe any time."),
    ]


class MockMailbox:
    def __init__(self, path: str | Path, me: str):
        self.path = Path(path)
        self.me = me.lower()

    # storage ------------------------------------------------------------
    def _load(self) -> dict:
        with _LOCK:
            if not self.path.exists():
                self.path.parent.mkdir(parents=True, exist_ok=True)
                data = {"emails": [], "next_uid": {}}
                self._save(data)
                for e in _seed(self.me):
                    self._add(data, e)
                self._save(data)
                return data
            return json.loads(self.path.read_text("utf-8"))

    def _save(self, data: dict):
        tmp = self.path.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(data, indent=1), "utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _add(data: dict, e: dict) -> dict:
        folder = e["folder"]
        uid = data["next_uid"].get(folder, 0) + 1
        data["next_uid"][folder] = uid
        e = {"cc": [], "attachments": [], "is_automated": False, **e, "uid": uid}
        data["emails"].append(e)
        return e

    @staticmethod
    def _view(e: dict, with_body: bool = False) -> dict:
        body = strip_quoted(e.get("body", ""))
        d = {k: e.get(k) for k in ("uid", "folder", "message_id", "in_reply_to", "references", "from_name",
                                   "from_addr", "to", "cc", "subject", "date", "is_automated", "attachments")}
        d["snippet"] = re.sub(r"\s+", " ", body)[:450]
        if with_body:
            d["body"] = body
        return d

    # public API ---------------------------------------------------------
    def max_uid(self, folder: str) -> int:
        return self._load()["next_uid"].get(folder, 0)

    def list_since(self, folder: str, since_uid: int, limit: int):
        new = sorted((e for e in self._load()["emails"] if e["folder"] == folder and e["uid"] > since_uid),
                     key=lambda e: e["uid"])
        page = new[:limit]
        return [self._view(e) for e in page], (page[-1]["uid"] if page else since_uid), len(new) > len(page)

    def search(self, folders, text, from_addr, subject, since_days, limit):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=since_days)).isoformat() if since_days else None
        terms = [w.lower() for w in (text or "").split()]
        out = []
        for e in self._load()["emails"]:
            if e["folder"] not in folders:
                continue
            if cutoff and e["date"] < cutoff:
                continue
            if from_addr and from_addr.lower() not in (e["from_addr"] or "").lower() and from_addr.lower() not in [x.lower() for x in e["to"]]:
                continue
            if subject and _norm(subject) not in _norm(e["subject"]):
                continue
            hay = f'{e["subject"]} {e.get("body", "")} {e["from_name"]} {e["from_addr"]}'.lower()
            if any(t not in hay for t in terms):
                continue
            out.append(e)
        out.sort(key=lambda e: e["date"], reverse=True)
        return [self._view(e) for e in out[:limit]]

    def read(self, folder: str, uid: int):
        for e in self._load()["emails"]:
            if e["folder"] == folder and e["uid"] == uid:
                return self._view(e, with_body=True)
        return None

    def inject(self, from_name: str, from_addr: str, subject: str, body: str, folder: str = "INBOX",
               to: list[str] | None = None, automated: bool = False, in_reply_to: str | None = None) -> dict:
        """Simulate a new email arriving. 'Re:' subjects auto-thread onto the original conversation."""
        with _LOCK:
            data = self._load()
            refs: list[str] = []
            if _SUBJ_RE.match(subject or "") or in_reply_to:
                same = sorted((e for e in data["emails"] if _norm(e["subject"]) == _norm(subject)),
                              key=lambda e: e["date"])
                if same:
                    root = (same[0].get("references") or [same[0]["message_id"]])[0]
                    refs = [root]
                    in_reply_to = in_reply_to or same[-1]["message_id"]
                    if in_reply_to != root:
                        refs.append(in_reply_to)
            e = self._add(data, dict(
                folder=folder, message_id=f"<{uuid.uuid4().hex[:12]}@mock.local>", in_reply_to=in_reply_to,
                references=refs, from_name=from_name, from_addr=from_addr.lower(), to=to or [self.me],
                date=datetime.now(timezone.utc).isoformat(timespec="seconds"), subject=subject, body=body,
                is_automated=automated))
            self._save(data)
            return self._view(e)

    def create_draft(self, to, subject, body, in_reply_to=None, references=None) -> str:
        e = self.inject("Me", self.me, subject, body, folder="Drafts", to=[to], in_reply_to=in_reply_to)
        return e["message_id"]

    def send(self, to, subject, body, in_reply_to=None, references=None) -> str:
        e = self.inject("Me", self.me, subject, body, folder="Sent", to=[to], in_reply_to=in_reply_to)
        return e["message_id"]
