export function dueInfo(iso) {
  if (!iso) return null;
  const due = new Date(iso);
  const ms = due - Date.now();
  const abs = Math.abs(ms);
  const m = Math.round(abs / 60000);
  const h = Math.round(abs / 3600000);
  const d = Math.round(abs / 86400000);
  const span = abs < 5400000 ? `${Math.max(m, 1)} min` : abs < 129600000 ? `${h} h` : `${d} d`;
  const when = due.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
  return {
    label: ms < 0 ? `Overdue ${span}` : `Due in ${span}`,
    when,
    tone: ms < 0 ? "late" : ms < 6 * 3600000 ? "soon" : "calm",
  };
}

export function timeOf(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
