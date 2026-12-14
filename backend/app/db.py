from __future__ import annotations

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role TEXT NOT NULL,                 -- user | assistant
  kind TEXT NOT NULL DEFAULT 'text',  -- text | alert | draft | note
  content TEXT NOT NULL DEFAULT '',
  payload TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_key TEXT NOT NULL,
  subject_norm TEXT,
  sender TEXT,
  title TEXT NOT NULL,
  summary TEXT, action TEXT, insight TEXT,
  status TEXT NOT NULL DEFAULT 'open',   -- open | snoozed | done | dismissed
  priority TEXT NOT NULL DEFAULT 'medium',
  due_at TEXT,
  requires_reply INTEGER NOT NULL DEFAULT 0,
  source_message_id TEXT, source_uid INTEGER, source_folder TEXT, source_subject TEXT,
  related TEXT,
  reminders_sent TEXT NOT NULL DEFAULT '[]',
  snooze_until TEXT,
  close_reason TEXT,
  created_at TEXT, updated_at TEXT, closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_thread ON tasks(thread_key);
CREATE INDEX IF NOT EXISTS idx_tasks_subject ON tasks(subject_norm);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE TABLE IF NOT EXISTS processed(
  message_id TEXT PRIMARY KEY, folder TEXT, uid INTEGER, thread_key TEXT,
  verdict TEXT, processed_at TEXT
);
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER, message_row_id INTEGER,
  to_addr TEXT, subject TEXT, body TEXT, in_reply_to TEXT, refs TEXT,
  status TEXT NOT NULL DEFAULT 'pending',   -- pending | sending | sent | failed | discarded
  error TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
"""


class DB:
    def __init__(self, path):
        self.path = str(path)
        self.conn: aiosqlite.Connection | None = None

    async def connect(self):
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()

    async def close(self):
        if self.conn:
            await self.conn.close()

    async def execute(self, sql: str, params=()) -> tuple[int, int]:
        cur = await self.conn.execute(sql, params)
        await self.conn.commit()
        out = (cur.lastrowid, cur.rowcount)
        await cur.close()
        return out

    async def one(self, sql: str, params=()) -> dict | None:
        cur = await self.conn.execute(sql, params)
        row = await cur.fetchone()
        await cur.close()
        return dict(row) if row else None

    async def all(self, sql: str, params=()) -> list[dict]:
        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        await cur.close()
        return [dict(r) for r in rows]

    async def kv_get(self, key: str, default=None):
        row = await self.one("SELECT value FROM kv WHERE key=?", (key,))
        return row["value"] if row else default

    async def kv_set(self, key: str, value):
        await self.execute(
            "INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
