import { useState } from "react";

const PRESETS = {
  "Deadline email": { from_name: "Priya Nair", from_addr: "priya.nair@northwind.example", subject: "Re: Q3 roadmap review",
    body: "Quick change: leadership moved the review up to tomorrow at 11 AM. Could you send me the deck by tomorrow 9 AM so I can pre-read it? Please include the vendor migration risk we discussed.\n\nThanks,\nPriya" },
  "Payment reminder": { from_name: "Rahul Mehta", from_addr: "rahul.mehta@acme-finance.example", subject: "Re: Vendor invoice INV-2041 approval",
    body: "Gentle reminder - INV-2041 still needs your approval. Please approve it by end of day tomorrow or CloudHost will charge a late fee.\n\nRahul" },
  "Just a thank-you": { from_name: "Priya Nair", from_addr: "priya.nair@northwind.example", subject: "Re: Q3 roadmap review",
    body: "Thanks, got it - talk soon!\n\nPriya" },
  "Newsletter": { from_name: "Product Digest", from_addr: "digest@productdigest.example", subject: "This week in product", automated: true,
    body: "Your weekly roundup of launches. Unsubscribe any time." },
};

export default function DemoModal({ onClose }) {
  const [form, setForm] = useState(PRESETS["Deadline email"]);
  const [state, setState] = useState("idle");

  const submit = async () => {
    setState("sending");
    try {
      const r = await fetch("/api/dev/inject-email", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form) });
      setState(r.ok ? "sent" : "error");
    } catch { setState("error"); }
  };

  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="Simulate incoming email">
        <div className="popover-head"><strong>Simulate an incoming email</strong>
          <button className="icon-btn" onClick={onClose} aria-label="Close">×</button></div>
        <p className="muted small pad-x">Drops a message into the demo inbox. Herald notices it on its own, within a poll interval.</p>
        <div className="chips">
          {Object.keys(PRESETS).map((k) => <button key={k} className="chip" onClick={() => { setForm(PRESETS[k]); setState("idle"); }}>{k}</button>)}
        </div>
        <label>From<input value={`${form.from_name} <${form.from_addr}>`} readOnly /></label>
        <label>Subject<input value={form.subject} onChange={(e) => setForm({ ...form, subject: e.target.value })} /></label>
        <label>Body<textarea rows={6} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></label>
        <div className="alert-actions">
          <button className="btn primary" onClick={submit} disabled={state === "sending"}>Deliver to inbox</button>
          {state === "sent" && <span className="ok-text">Delivered — watch the chat.</span>}
          {state === "error" && <span className="error-text">Couldn’t deliver (is the backend running in mock mode?)</span>}
        </div>
      </div>
    </div>
  );
}
