import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_tmp = tempfile.mkdtemp(prefix="herald-test-")
os.environ.update({"DATA_DIR": _tmp, "ANTHROPIC_API_KEY": "", "EMAIL_BACKEND": "mock", "POLL_INTERVAL_SECONDS": "1",
                   "REMINDER_INTERVAL_SECONDS": "1", "USER_TIMEZONE": "UTC", "EMAIL_ADDRESS": "me@example.com"})
