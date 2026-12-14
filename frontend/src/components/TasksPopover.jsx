import { dueInfo } from "../lib.js";

export default function TasksPopover({ tasks, onAction, onClose }) {
  return (
    <div className="popover" role="dialog" aria-label="Open tasks">
      <div className="popover-head">
        <strong>Open tasks</strong>
        <button className="icon-btn" onClick={onClose} aria-label="Close">×</button>
      </div>
      {tasks.length === 0 && <p className="muted pad">Nothing waiting on you.</p>}
      <ul className="task-list">
        {tasks.map((t) => {
          const d = dueInfo(t.due_at);
          return (
            <li key={t.id} className={`task p-${t.priority}`}>
              <div>
                <div className="task-title">{t.title}</div>
                <div className="muted small">
                  {t.status === "snoozed" ? "Snoozed" : d ? `${d.label} · ${d.when}` : "No deadline"} · {t.sender}
                </div>
              </div>
              <button className="btn small" onClick={() => onAction(t.id, "done")}>Done</button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
