"""Central configuration. All secrets come from environment / .env (never committed)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
load_dotenv(ROOT / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    chat_model: str = os.getenv("CHAT_MODEL", "claude-sonnet-4-6")
    enrich_model: str = os.getenv("ENRICH_MODEL", os.getenv("CHAT_MODEL", "claude-sonnet-4-6"))
    triage_model: str = os.getenv("TRIAGE_MODEL", "claude-haiku-4-5")

    email_backend: str = os.getenv("EMAIL_BACKEND", "mock").lower()
    email_address: str = os.getenv("EMAIL_ADDRESS", "") or "me@example.com"
    poll_interval: int = _int("POLL_INTERVAL_SECONDS", 15)
    reminder_interval: int = _int("REMINDER_INTERVAL_SECONDS", 30)
    backfill_hours: int = _int("BACKFILL_HOURS", 0)
    user_timezone: str = os.getenv("USER_TIMEZONE", "UTC")
    user_name: str = os.getenv("USER_NAME", "") or "there"

    data_dir: Path = Path(os.getenv("DATA_DIR", str(ROOT / "data")))

    # context / efficiency knobs
    history_window: int = 40          # max stored messages sent to the LLM
    summary_trigger: int = 40         # summarise when un-summarised history exceeds this
    summary_keep: int = 16            # keep this many most-recent messages verbatim
    max_tool_iterations: int = 6
    email_body_chars: int = 2500      # body chars sent to the LLM per email
    tool_result_chars: int = 6000     # cap on any tool result fed back to the LLM
    triage_batch_size: int = 10

    @property
    def db_path(self) -> Path:
        return self.data_dir / "assistant.db"

    @property
    def mock_mailbox_path(self) -> Path:
        return self.data_dir / "mock_mailbox.json"

    def mcp_env(self) -> dict[str, str]:
        """Environment handed ONLY to the MCP email subprocess.
        Credentials live here and never reach the LLM, the DB, the logs or the browser."""
        keys = [
            "EMAIL_BACKEND", "EMAIL_ADDRESS", "EMAIL_APP_PASSWORD", "IMAP_HOST", "IMAP_PORT",
            "SMTP_HOST", "SMTP_PORT", "INBOX_FOLDER", "SENT_FOLDER", "DRAFTS_FOLDER", "USER_NAME",
        ]
        env = {k: os.environ[k] for k in keys if k in os.environ}
        env["EMAIL_BACKEND"] = self.email_backend
        env["EMAIL_ADDRESS"] = self.email_address
        env["MOCK_MAILBOX_PATH"] = str(self.mock_mailbox_path)
        return env


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
