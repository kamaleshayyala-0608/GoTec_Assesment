"""Pure helpers for turning raw RFC-822 bytes into compact, LLM-friendly dicts."""
from __future__ import annotations

import email
import html as htmllib
import re
from datetime import datetime, timezone
from email import policy
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

AUTOMATED_FROM = re.compile(r"(no-?reply|do-?not-?reply|mailer-daemon|notifications?@|newsletter|bounce|digest@)", re.I)
_QUOTE_CUT = [
    re.compile(r"^\s*On .{5,200} wrote:\s*$", re.I),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.I),
    re.compile(r"^\s*From:\s.+$", re.I),          # outlook style header block
    re.compile(r"^_{5,}$"),
]


def html_to_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    h = htmllib.unescape(h)
    return re.sub(r"[ \t\xa0]+", " ", h)


def strip_quoted(text: str) -> str:
    """Drop quoted history so the LLM only sees what is new in this message."""
    out: list[str] = []
    for line in text.splitlines():
        if any(p.match(line) for p in _QUOTE_CUT) and out:
            break
        if line.lstrip().startswith(">"):
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def extract_text(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        text = html_to_text(text)
    return text.strip()


def _ids(value: str | None) -> list[str]:
    return re.findall(r"<[^>]+>", value or "")


def _to_utc_iso(value: str | None) -> str:
    try:
        d = parsedate_to_datetime(value)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
    except Exception:
        d = datetime.now(timezone.utc)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_message(raw: bytes, folder: str, uid: int, with_body: bool = False, snippet_len: int = 450) -> dict:
    msg = email.message_from_bytes(raw, policy=policy.default)
    name, addr = parseaddr(str(msg.get("From", "")))
    addr = addr.lower()
    body = strip_quoted(extract_text(msg))
    mid = (str(msg.get("Message-ID") or "")).strip() or f"{folder}:{uid}"
    refs = _ids(str(msg.get("References") or ""))
    irt = (_ids(str(msg.get("In-Reply-To") or "")) or [None])[0]
    try:
        attachments = [a.get_filename() or "attachment" for a in msg.iter_attachments()]
    except Exception:
        attachments = []
    automated = bool(
        msg.get("List-Unsubscribe")
        or str(msg.get("Precedence", "")).lower() in ("bulk", "list", "junk")
        or str(msg.get("Auto-Submitted", "no")).lower() != "no"
        or AUTOMATED_FROM.search(addr or "")
    )
    d = {
        "uid": uid, "folder": folder, "message_id": mid, "in_reply_to": irt, "references": refs,
        "from_name": name, "from_addr": addr,
        "to": [a.lower() for _, a in getaddresses([str(x) for x in msg.get_all("To", [])]) if a],
        "cc": [a.lower() for _, a in getaddresses([str(x) for x in msg.get_all("Cc", [])]) if a],
        "subject": str(msg.get("Subject", "") or "(no subject)"),
        "date": _to_utc_iso(str(msg.get("Date") or "")),
        "snippet": re.sub(r"\s+", " ", body)[:snippet_len],
        "is_automated": automated,
        "attachments": attachments,
    }
    if with_body:
        d["body"] = body
    return d
