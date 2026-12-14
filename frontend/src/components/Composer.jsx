import { useRef, useState } from "react";

const SUGGESTIONS = ["What needs my attention today?", "Summarise what I’ve handled", "Which deadline is closest?"];

export default function Composer({ onSend, disabled, empty }) {
  const [text, setText] = useState("");
  const ref = useRef(null);

  const submit = (v = text) => {
    if (!v.trim()) return;
    onSend(v);
    setText("");
    if (ref.current) ref.current.style.height = "auto";
    if (typeof Notification !== "undefined" && Notification.permission === "default") Notification.requestPermission();
  };

  return (
    <div className="composer-wrap">
      {empty && (
        <div className="suggestions">
          {SUGGESTIONS.map((s) => <button key={s} className="chip" onClick={() => submit(s)}>{s}</button>)}
        </div>
      )}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        <textarea
          ref={ref} rows={1} value={text} placeholder="Ask about your email, or just wait — I’ll speak up when something needs you."
          onChange={(e) => { setText(e.target.value); e.target.style.height = "auto"; e.target.style.height = Math.min(e.target.scrollHeight, 160) + "px"; }}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
          aria-label="Message Herald"
        />
        <button type="submit" className="send" disabled={disabled || !text.trim()} aria-label="Send">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
        </button>
      </form>
    </div>
  );
}
