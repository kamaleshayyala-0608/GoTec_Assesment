import { useState } from "react";
import Markdown from "react-markdown";
import { dueInfo, timeOf } from "../lib.js";

const VARIANT = { new: "New", update: "Updated", reminder: "Reminder", autoclose: "Closed for you" };

export default function AlertCard({ msg, task, onAction, onDraft }) {
  const { variant, task_id, task: snap } = msg.payload;
  const t = task || { ...snap, status: snap.status };   // live task if still open, else the snapshot
  const live = !!task;
  const state = live ? (task.status === "snoozed" ? "snoozed" : "open") : (snap.status === "open" ? "closed" : snap.status);
  const closed = !live && state !== "open";
  const due = dueInfo(t.due_at);
  const [showRel, setShowRel] = useState(false);
  const rel = t.related || [];

  return (
    <article className={`alert p-${t.priority} ${closed ? "is-closed" : ""}`} aria-label="Proactive alert">
      <header className="alert-head">
        <span className="alert-kind">{VARIANT[variant] || "Alert"}</span>
        <span className="alert-time">{timeOf(msg.created_at)}</span>
        {due && live && variant !== "autoclose" && (
          <span className={`due due-${due.tone}`} title={due.when}>{due.label}</span>
        )}
      </header>

      <div className="alert-body"><Markdown>{msg.content}</Markdown></div>

      {t.insight && variant !== "reminder" && <p className="alert-insight">{t.insight}</p>}

      {rel.length > 0 && variant !== "reminder" && (
        <div className="related">
          <button className="link" onClick={() => setShowRel((v) => !v)} aria-expanded={showRel}>
            Based on {rel.length} related email{rel.length > 1 ? "s" : ""}
          </button>
          {showRel && (
            <ul>
              {rel.map((r) => (
                <li key={r.message_id}><b>{r.from}</b> · {r.subject}
                  <span className="muted"> · {new Date(r.date).toLocaleDateString([], { month: "short", day: "numeric" })}</span></li>
              ))}
            </ul>
          )}
        </div>
      )}

      {live && variant !== "autoclose" && (
        <footer className="alert-actions">
          {t.requires_reply && <button className="btn primary" onClick={() => onDraft(task_id)}>Draft reply</button>}
          <button className="btn" onClick={() => onAction(task_id, "done")}>Mark done</button>
          <button className="btn" onClick={() => onAction(task_id, "snooze", state === "snoozed" ? 4 : 1)}>
            {state === "snoozed" ? "Snoozed · +4 h" : "Snooze 1 h"}
          </button>
          <button className="btn ghost" onClick={() => onAction(task_id, "dismiss")}>Dismiss</button>
        </footer>
      )}
      {closed && (
        <footer className="alert-actions resolved">
          <span>{state === "dismissed" ? "Dismissed" : "Done"}{snap.close_reason ? "" : ""}</span>
          <button className="btn ghost" onClick={() => onAction(task_id, "reopen")}>Reopen</button>
        </footer>
      )}
      {!live && variant === "autoclose" && (
        <footer className="alert-actions resolved">
          <span>Marked done</span>
          <button className="btn ghost" onClick={() => onAction(task_id, "reopen")}>Reopen</button>
        </footer>
      )}
    </article>
  );
}
