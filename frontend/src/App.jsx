import { useEffect, useMemo, useRef, useState } from "react";
import Markdown from "react-markdown";
import { useHerald } from "./useHerald.js";
import AlertCard from "./components/AlertCard.jsx";
import DraftCard from "./components/DraftCard.jsx";
import Composer from "./components/Composer.jsx";
import TasksPopover from "./components/TasksPopover.jsx";
import DemoModal from "./components/DemoModal.jsx";

export default function App() {
  const h = useHerald();
  const [showTasks, setShowTasks] = useState(false);
  const [showDemo, setShowDemo] = useState(false);
  const endRef = useRef(null);
  const liveTasks = useMemo(() => Object.fromEntries(h.tasks.map((t) => [t.id, t])), [h.tasks]);
  const streamEntries = Object.entries(h.streams);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); },
    [h.messages.length, streamEntries.map(([, v]) => v.length).join(","), h.thinking, h.tool]);

  const mcpDown = h.status && !h.status.mcp;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden><svg viewBox="0 0 32 32" width="22" height="22" fill="none" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round"><path d="M7 21V11l9 6.5L25 11v10" /></svg></span>
          <div><div className="wordmark">Herald</div>
            <div className="sub"><span className={`dot ${h.connected && h.status?.mcp ? "on" : "off"}`} />
              {h.status ? `Watching ${h.status.account}` : "Connecting…"}</div></div>
        </div>
        <div className="top-actions">
          {h.status?.mock && <button className="btn small" onClick={() => setShowDemo(true)}>Simulate email</button>}
          <div className="rel">
            <button className="btn small tasks-btn" onClick={() => setShowTasks((v) => !v)} aria-expanded={showTasks}>
              {h.tasks.length ? <><b>{h.tasks.length}</b> open</> : "All clear"}
            </button>
            {showTasks && <TasksPopover tasks={h.tasks} onAction={h.taskAction} onClose={() => setShowTasks(false)} />}
          </div>
        </div>
      </header>

      {(mcpDown || !h.connected || h.notice || (h.status && !h.status.llm)) && (
        <div className="banners" role="status">
          {!h.connected && <div className="banner warn">Lost connection to Herald — reconnecting…</div>}
          {h.connected && mcpDown && <div className="banner warn">Email connection is down. Retrying automatically{h.status.mcp_error ? ` (${h.status.mcp_error})` : ""}.</div>}
          {h.status && !h.status.llm && <div className="banner info">No API key set: alerts use basic rules and chat is limited. Add <code>ANTHROPIC_API_KEY</code> to <code>.env</code>.</div>}
          {h.notice && <div className="banner warn">{h.notice}</div>}
        </div>
      )}

      <main className="thread" aria-live="polite">
        {h.messages.length === 0 && (
          <div className="empty">
            <h1>Nothing needs you right now.</h1>
            <p>I’m reading your inbox in the background. If something has a deadline or needs a reply, I’ll message you here first.</p>
          </div>
        )}

        {h.messages.map((m) => {
          if (m.kind === "alert") return <AlertCard key={m.id} msg={m} task={liveTasks[m.payload.task_id]} onAction={h.taskAction} onDraft={h.draftReply} />;
          if (m.kind === "draft") return <DraftCard key={m.id} msg={m} onApprove={h.approveDraft} onDiscard={h.discardDraft} />;
          if (m.kind === "note") return <div key={m.id} className="note">{m.content}</div>;
          return m.role === "user"
            ? <div key={m.id} className="row user"><div className="bubble">{m.content}</div></div>
            : <div key={m.id} className="row bot"><div className="prose"><Markdown>{m.content}</Markdown></div></div>;
        })}

        {streamEntries.map(([id, text]) => text && <div key={id} className="row bot"><div className="prose"><Markdown>{text}</Markdown></div></div>)}

        {(h.thinking && streamEntries.every(([, t]) => !t)) && (
          <div className="row bot"><div className="typing" aria-label="Herald is working">
            <i /><i /><i />{h.tool && <span>{h.tool}…</span>}</div></div>
        )}
        <div ref={endRef} />
      </main>

      <Composer onSend={h.sendMessage} disabled={!h.connected || h.thinking} empty={h.messages.length === 0} />
      {showDemo && <DemoModal onClose={() => setShowDemo(false)} />}
    </div>
  );
}
