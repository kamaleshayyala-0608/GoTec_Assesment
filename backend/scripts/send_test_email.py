#!/usr/bin/env python3
"""Introduce a new email while the app is running (for the demo).

  python scripts/send_test_email.py --preset deadline
  python scripts/send_test_email.py --preset reminder
  python scripts/send_test_email.py --preset thanks
  python scripts/send_test_email.py --subject "Hi" --body "..."

mock backend → writes straight into the demo mailbox.
imap backend → sends via SMTP from your TEST account to itself (so it lands in the inbox)."""
import argparse
import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

PRESETS = {
    "deadline": ("Priya Nair", "priya.nair@northwind.example", "Re: Q3 roadmap review",
                 "Quick change: leadership moved the review up to tomorrow at 11 AM. Could you send me the deck by "
                 "tomorrow 9 AM so I can pre-read it? Please include the vendor migration risk we discussed.\n\nThanks,\nPriya"),
    "reminder": ("Rahul Mehta", "rahul.mehta@acme-finance.example", "Re: Vendor invoice INV-2041 approval",
                 "Gentle reminder - INV-2041 still needs your approval. Please approve it by end of day tomorrow or "
                 "CloudHost will charge a late fee.\n\nRahul"),
    "thanks": ("Priya Nair", "priya.nair@northwind.example", "Re: Q3 roadmap review",
               "Thanks, got it - talk soon!\n\nPriya"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", choices=PRESETS)
    ap.add_argument("--from-name", default="Priya Nair")
    ap.add_argument("--from-addr", default="priya.nair@northwind.example")
    ap.add_argument("--subject")
    ap.add_argument("--body")
    a = ap.parse_args()
    if a.preset:
        name, addr, subject, body = PRESETS[a.preset]
    else:
        if not (a.subject and a.body):
            ap.error("give --preset or both --subject and --body")
        name, addr, subject, body = a.from_name, a.from_addr, a.subject, a.body

    backend = os.getenv("EMAIL_BACKEND", "mock").lower()
    me = os.getenv("EMAIL_ADDRESS", "me@example.com")
    if backend == "mock":
        from mcp_email_server.mock_backend import MockMailbox
        data_dir = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
        MockMailbox(data_dir / "mock_mailbox.json", me).inject(name, addr, subject, body)
        print(f"✔ injected into mock inbox: {subject!r} from {name}")
    else:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = f"{name} <{me}>", me, subject
        msg.set_content(body)
        with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "465"))) as s:
            s.login(me, os.environ["EMAIL_APP_PASSWORD"])
            s.send_message(msg)
        print(f"✔ sent test email to {me}: {subject!r}")


if __name__ == "__main__":
    main()
