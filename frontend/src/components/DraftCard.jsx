import { useState } from "react";

const STATE = { pending: "Waiting for your approval", sending: "Sending…", sent: "Sent", failed: "Couldn’t send", discarded: "Discarded" };

export default function DraftCard({ msg, onApprove, onDiscard }) {
  const d = msg.payload;
  const editable = d.status === "pending" || d.status === "failed";
  const [subject, setSubject] = useState(d.subject);
  const [body, setBody] = useState(d.body);
  const dirty = subject !== d.subject || body !== d.body;

  return (
    <article className={`draft s-${d.status}`} aria-label="Email draft">
      <header className="draft-head">
        <strong>Draft to {d.to_addr}</strong>
        <span className={`pill st-${d.status}`}>{STATE[d.status] || d.status}</span>
      </header>
      {editable ? (
        <>
          <input className="draft-subject" value={subject} onChange={(e) => setSubject(e.target.value)} aria-label="Subject" />
          <textarea className="draft-body" rows={Math.min(14, Math.max(5, body.split("\n").length + 1))}
            value={body} onChange={(e) => setBody(e.target.value)} aria-label="Message body" />
        </>
      ) : (
        <>
          <div className="draft-subject ro">{d.subject}</div>
          <pre className="draft-body ro">{d.body}</pre>
        </>
      )}
      {d.error && <p className="error-text">{d.error}</p>}
      {editable && (
        <footer className="alert-actions">
          <button className="btn primary" onClick={() => onApprove(d.draft_id, dirty ? { subject, body } : undefined)}>
            {d.status === "failed" ? "Retry sending" : "Approve and send"}
          </button>
          <button className="btn ghost" onClick={() => onDiscard(d.draft_id)}>Discard</button>
        </footer>
      )}
    </article>
  );
}
