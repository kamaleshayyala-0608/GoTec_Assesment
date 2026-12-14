import { useCallback, useEffect, useRef, useState } from "react";

const wsUrl = () => `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;

/** Single-session connection to the assistant: transcript, live tasks, streaming text, status. */
export function useHerald() {
  const [messages, setMessages] = useState([]);
  const [tasks, setTasks] = useState([]);
  const [status, setStatus] = useState(null);
  const [connected, setConnected] = useState(false);
  const [streams, setStreams] = useState({});      // tmp id -> text being streamed
  const [thinking, setThinking] = useState(false);
  const [tool, setTool] = useState(null);
  const [notice, setNotice] = useState(null);
  const ws = useRef(null);
  const retry = useRef(0);

  const upsert = (list, msg) => {
    const i = list.findIndex((m) => m.id === msg.id);
    if (i === -1) return [...list, msg];
    const next = list.slice();
    next[i] = msg;
    return next;
  };

  useEffect(() => {
    let closed = false;
    let timer;
    let ping;

    const connect = () => {
      const s = new WebSocket(wsUrl());
      ws.current = s;
      s.onopen = () => {
        retry.current = 0;
        setConnected(true);
        ping = setInterval(() => s.readyState === 1 && s.send(JSON.stringify({ type: "ping" })), 25000);
      };
      s.onclose = () => {
        clearInterval(ping);
        setConnected(false);
        if (closed) return;
        retry.current += 1;
        timer = setTimeout(connect, Math.min(1000 * 2 ** retry.current, 10000));
      };
      s.onmessage = (ev) => {
        const e = JSON.parse(ev.data);
        switch (e.type) {
          case "snapshot":
            setMessages(e.messages); setTasks(e.tasks); setStatus(e.status); setStreams({}); setThinking(false);
            break;
          case "message":
            setMessages((l) => upsert(l, e.message));
            if (e.message.kind === "alert" && document.hidden && Notification?.permission === "granted") {
              new Notification("Herald", { body: e.message.content.replace(/\*\*/g, "").slice(0, 140) });
            }
            break;
          case "draft_update":
            setMessages((l) => upsert(l, e.message));
            break;
          case "assistant_delta":
            setTool(null);
            setStreams((m) => ({ ...m, [e.tmp]: (m[e.tmp] || "") + e.text }));
            break;
          case "assistant_end":
            // the persisted message arrives via "message"; drop the temp bubble
            setStreams((m) => { const { [e.tmp]: _drop, ...rest } = m; return rest; });
            break;
          case "tool_status":
            setTool(e.state === "running" ? e.label : null);
            break;
          case "tasks": setTasks(e.tasks); break;
          case "status": setStatus(e.status); break;
          case "agent_state": setThinking(e.state === "thinking"); if (e.state !== "thinking") setTool(null); break;
          case "error": setNotice(e.text); setTimeout(() => setNotice(null), 6000); break;
          default: break;
        }
      };
    };
    connect();
    return () => { closed = true; clearTimeout(timer); clearInterval(ping); ws.current?.close(); };
  }, []);

  const send = useCallback((obj) => {
    if (ws.current?.readyState === 1) ws.current.send(JSON.stringify(obj));
    else setNotice("Not connected — reconnecting…");
  }, []);

  return {
    messages, tasks, status, connected, streams, thinking, tool, notice,
    sendMessage: (text) => send({ type: "user_message", text }),
    taskAction: (task_id, action, hours) => send({ type: "task_action", task_id, action, hours }),
    draftReply: (task_id) => send({ type: "draft_reply", task_id }),
    approveDraft: (draft_id, edits) => send({ type: "approve_draft", draft_id, edits }),
    discardDraft: (draft_id) => send({ type: "discard_draft", draft_id }),
  };
}
