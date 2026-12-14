# Herald — a proactive personal AI assistant for your inbox

Herald watches an email account in the background (through **MCP**), works out what needs your attention,
and **messages you first** — deadline alerts, reminders, follow-up drafts — in a single chat page.
It tracks what you've completed or dismissed so you are never nagged twice.

Built for the GoTec.AI *Proactive Personal AI Assistant* assignment.
Stack: **React (Vite) · FastAPI · MCP (official Python SDK) · Anthropic Claude · SQLite**.

---

## 1. What it does (mapped to the brief)

| Requirement | Where / how |
|---|---|
| **Single chat session**, modern UI, no sidebar | `frontend/` – one continuous, persisted transcript. Open tasks live in a small popover, not a sidebar. |
| **Email via MCP** (search, read, threads) | `backend/mcp_email_server/` is a real MCP server (stdio). The backend talks to email *only* through MCP tools: `list_recent_emails`, `search_emails`, `get_thread`, `read_email`, `create_draft`, `send_email`. IMAP/SMTP backend for a real mailbox, plus a file-backed mock mailbox for credential-free demos. |
| **Proactive behaviour** | `poller.py` polls via MCP in the background (no LLM calls) → `pipeline.py` triages new mail → alert is pushed over WebSocket without any user prompt. `reminders.py` fires 24 h / 3 h / 1 h / overdue reminders and snooze expiry. |
| **Context & reasoning** | Related threads are fetched over MCP and a reasoning call connects them ("Priya already sent the pricing sheet; you promised her the deck before Thursday"). Rolling summary + sliding window + live task snapshot. Priority ranking. Done/dismissed/snoozed state prevents duplicate alerts. |
| **Action execution with approval** | The chat model can only call `prepare_draft`. **No tool lets the model send.** Sending happens only when the user presses *Approve and send*; the DB claim is atomic so double-clicks can't send twice. |
| **Reliability & efficiency** | See §6 and §7. |

---

## 2. Quick start (≈2 minutes, no email credentials)

Prerequisites: Python 3.10+, Node 18+.

```bash
git clone <your-repo-url> && cd gotec-proactive-assistant
cp .env.example .env          # add ANTHROPIC_API_KEY=... (optional but recommended)

# backend
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                    # → http://localhost:5173
```

Production-style single process: `cd frontend && npm run build`, then the FastAPI app serves `frontend/dist` at <http://localhost:8000>.

`EMAIL_BACKEND=mock` (default) creates `data/mock_mailbox.json` seeded with a small realistic inbox
(a Q3-roadmap thread, a pending invoice approval, a newsletter, and a promise you made in Sent mail).
**Without** `ANTHROPIC_API_KEY` the app runs in *heuristic mode*: proactive alerts still work (rules + date parsing); chat is limited.

### Using a real mailbox (test account only)

1. Create a **throw-away Gmail account**, enable 2-Step Verification, then create an **App Password** (Google Account → Security → App passwords).
2. Gmail → Settings → Forwarding and POP/IMAP → *Enable IMAP*.
3. In `.env`:
   ```
   EMAIL_BACKEND=imap
   EMAIL_ADDRESS=your.test.account@gmail.com
   EMAIL_APP_PASSWORD=xxxxxxxxxxxxxxxx
   ```
   (Other providers: set `IMAP_HOST/PORT`, `SMTP_HOST/PORT`, and the `*_FOLDER` names.)
4. Restart the backend. On first start Herald records "now" as its starting point, so it reacts only to **new** mail
   (set `BACKFILL_HOURS=24` to also process the last day).

`.env` is git-ignored; credentials are passed only to the MCP subprocess and never reach the LLM, DB, logs or browser.

---

## 3. Demo script (3–5 min video)

1. Start the app, open the chat. It is empty: *"Nothing needs you right now."* Show the green "Watching …" status.
2. **Without typing anything**, introduce an email:
   - Mock mode: click **Simulate email → Deadline email → Deliver to inbox**, or run
     `python backend/scripts/send_test_email.py --preset deadline`
   - IMAP mode: same script (sends from the test account to itself), or send from another account.
3. Within one poll interval (~15 s) an **alert card appears on its own**: new deadline (tomorrow 9 AM), priority stripe, countdown, and
   *"Based on N related emails"* (the original thread, the pricing sheet already received, your earlier promise in Sent).
4. **Follow-up conversation**: "What exactly did Priya ask for?" → "Draft a reply saying I'll send it tonight." → a draft card appears;
   edit it, press **Approve and send** (nothing is sent before that). The task is closed automatically.
5. **Completed / dismissed handling**: inject *Payment reminder*, press **Dismiss**; inject the same ask again (or *Just a thank-you*) →
   **no duplicate alert**. Say "I already did the invoice" in chat → the assistant calls `update_task`.
6. Optional: **Snooze 1 h**, or open `http://localhost:8000/api/stats` to show LLM call/token accounting and verdict counts.

---

## 4. Architecture

```
                         ┌────────────────────────── FastAPI backend ───────────────────────────┐
 React chat (WebSocket)  │                                                                       │
 ┌───────────────────┐   │  Hub ◄── alerts / tasks / drafts / status / streaming tokens          │
 │ single transcript │◄──┤                                                                       │
 │ alert cards       │   │  Poller (every N s, NO LLM) ──► Pipeline                              │
 │ draft approval    │──►│                                   1. dedupe (processed table)         │
 │ task popover      │   │                                   2. free filters (automated/self)    │
 └───────────────────┘   │                                   3. batched triage  [small model]   │
                         │                                   4. related threads via MCP (free)   │
                         │                                   5. enrich + connect dots [big model]│
                         │                                   6. create/merge task → proactive msg│
                         │  Reminders (timer, templates, NO LLM)                                 │
                         │  Agent (chat): streaming tool loop ── local tools (tasks, prepare_draft)
                         │  Context: rolling summary + window + live state snapshot              │
                         │  SQLite: messages · tasks · processed · drafts · kv                   │
                         └───────────────┬───────────────────────────────────────────────────────┘
                                         │ MCP over stdio (supervised, auto-reconnect)
                         ┌───────────────▼────────────────┐
                         │ mcp_email_server (FastMCP)     │  credentials live only here
                         │  IMAP/SMTP  or  mock mailbox   │
                         └────────────────────────────────┘
```

**Proactive loop.** `Poller` asks MCP for UIDs above a stored cursor (INBOX and Sent). New mail goes through the pipeline; only mail that
survives free filters reaches the LLM. An actionable email becomes a *task* (thread-keyed), and a message is stored in the transcript and pushed live.
Because alerts are part of the transcript, the chat model remembers what it already told you.

**Dedup & lifecycle.** Each email is recorded in `processed`. Tasks are keyed by conversation (root `Message-ID`, falling back to subject + sender).
- Open task + new mail: alert only if deadline/priority/scope materially changed ("Updated"), otherwise merged silently.
- Done/dismissed task + new mail: re-raised only if it contains a genuinely new request (the triage prompt receives the existing task's state).
- You reply from your mail client → Sent-folder detection auto-closes the task ("Closed for you", with *Reopen*).
- Reminder thresholds (`24h/3h/1h/overdue`) are stored per task and fire once each; thresholds already passed at creation are pre-marked.

**Approval gate.** `prepare_draft` stores a draft and shows a card; it also saves a copy in the mailbox Drafts folder via MCP. `send_email` is invoked
only by the backend after the UI's `approve_draft` event, behind an atomic `pending→sending` DB update.

---

## 5. Key design decisions

- **Own MCP server** instead of a third-party one → full control of the tool surface (compact JSON, quoted-reply stripping, thread lookup, UID cursors) and a deterministic mock for demos/tests.
- **Two-stage LLM use.** Cheap batched triage (Haiku-class) decides *whether* to look closer; the bigger model runs only for actionable emails to connect related threads. Structured output through forced tool-calls, not JSON parsing.
- **Deterministic where possible.** Polling, dedup, reminders, snooze, UI buttons (done/dismiss) use zero LLM tokens.
- **The model cannot send.** Safety by construction rather than by prompt.
- **Single-session memory.** Rolling summary + last ~40 messages + a compact "open/recently closed tasks" snapshot (re-built every turn, so it's always current).
- **WebSocket push** for alerts and token streaming; the frontend reconnects with back-off and re-syncs from a snapshot.

## 6. Reliability

- MCP client is supervised: subprocess crash/timeouts → session torn down and rebuilt with exponential back-off; calls retry with bounded timeouts; UI shows a banner when the email link is down; chat tools return a clear error the model relays honestly.
- IMAP layer reuses one connection and transparently reconnects once on stale-socket errors.
- LLM errors → SDK retries (3×) then **heuristic fallback** for triage/enrichment, so alerts still flow. Chat degrades to a task list.
- Poller cursor only advances after a batch is ingested; a "poison" batch is skipped after 3 failed attempts. Processing is idempotent.
- Draft sending is idempotent and failures leave an editable draft with a *Retry* button.

## 7. Efficiency (tokens, latency, calls)

| Technique | Effect |
|---|---|
| Polling & reminders are LLM-free | Idle cost = 0 tokens |
| Automated/newsletter mail skipped unless it has an action keyword | No LLM call for most bulk mail |
| Batched triage (≤10 emails / call), small model | 1 call per poll batch |
| Snippets (≈450 chars) for triage; body truncated to 2,500 chars and quoted replies stripped for enrichment | Small prompts |
| Enrichment only for actionable mail; related-thread lookup done via MCP, not by the LLM | ≤1 big-model call per actionable email |
| Prompt caching on the static system prompt/tools | Cheaper chat turns |
| Rolling summary after the window overflows; tool results capped at 6 KB | Bounded context in a long single session |
| Tool-call loop capped at 6 iterations; `max_tokens` limits everywhere | Bounded latency/cost |
| Streaming tokens; per-iteration messages | Fast perceived latency |

`GET /api/stats` reports calls, input/output/cache tokens per purpose (triage / enrich / chat / summary) and verdict counts.

## 8. Security

- Secrets only via environment/`.env` (git-ignored; `.env.example` has placeholders). Use an app password on a **test account**.
- Credentials are handed only to the MCP subprocess; they are never put in prompts, the DB, logs, WebSocket payloads or the browser.
- Email content is treated as untrusted data: the chat model has no send tool, recipients are validated, and every outbound action needs explicit approval.
- `POST /api/dev/inject-email` exists only with `EMAIL_BACKEND=mock`.

## 9. Known limitations

- Polling (default 15 s) rather than IMAP IDLE / push; a Gmail push (Pub/Sub) or IDLE watcher would cut latency to ~1 s.
- Single user, single mailbox, no authentication on the local web app (intended for localhost).
- Auto-close on reply is heuristic (reply to the same thread + sender): a "will do tomorrow" reply also closes the task (it can be reopened).
- Tool calls made during a chat turn are not persisted in history—only the final text and task/draft state—to save tokens.
- Search uses IMAP `TEXT`/`SUBJECT` (substring) – no semantic/vector search; non-ASCII queries are limited.
- Attachments are listed by name but not parsed.
- Browser notifications only work while the tab is open (no service worker/push).
- LLM-resolved dates depend on `USER_TIMEZONE`; set it correctly in `.env`.
- Not tested against providers other than Gmail-style IMAP.

## 10. Tests

```bash
cd backend && pytest -q
```
`test_core.py` covers subject/thread normalisation, reminder thresholds, quote stripping and the heuristic fallback.
`test_e2e.py` boots the real app + MCP subprocess with the mock mailbox and **no LLM**, and verifies: seed mail doesn't alert; a new deadline email
produces a proactive alert; a repeat of the same ask produces no duplicate; completing a task silences it; a thank-you stays silent;
and a draft can't be sent twice.

## 11. Project layout

```
backend/
  app/            main.py (API+WS) · pipeline.py · poller.py · reminders.py · agent.py · context.py
                  drafts.py · tasks.py · mcp_client.py · llm.py · heuristics.py · db.py · services.py
  mcp_email_server/  server.py (MCP tools) · imap_backend.py · mock_backend.py · emailutil.py
  scripts/send_test_email.py      tests/
frontend/src/     App.jsx · useHerald.js · components/{AlertCard,DraftCard,Composer,TasksPopover,DemoModal}.jsx · styles.css
.env.example · .gitignore · README.md
```

Reset the demo any time: stop the backend and `rm -rf data/`.
