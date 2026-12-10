import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { PhoneIncoming, PhoneOff } from "lucide-react";
import { API_BASE } from "./api";
import { getToken, onTokenChange } from "./auth";

type Pop = {
  call_id: string;
  phone_masked: string;
  ivr_choice: string | null;
  patients: { id: string; name: string; mrn: string; next_appointment: { starts_at: string; doctor: string | null; restricted: boolean } | null }[];
  ended?: boolean;
};

const LABELS: Record<string, string> = {
  available: "Available", busy: "On a call", wrap_up: "Wrap-up", away: "Away", offline: "Offline",
};

// Live connection for agents: heartbeat every 20 s, status changes, and the screen pop when they pick up.
export default function AgentConsole() {
  const [status, setStatus] = useState("offline");
  const [connected, setConnected] = useState(false);
  const [pop, setPop] = useState<Pop | null>(null);
  const [note, setNote] = useState<string>();
  const socket = useRef<WebSocket | null>(null);

  useEffect(() => {
    let stopped = false;
    let retry = 1000;
    let heartbeat: number | undefined;

    function open() {
      const ws = new WebSocket(`${API_BASE.replace(/^http/, "ws")}/ws/agent`);
      socket.current = ws;
      // The token goes in the first message, never the URL, so it can't end up in server logs.
      ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token: getToken() }));
      ws.onmessage = (event) => {
        const message = JSON.parse(event.data);
        if (message.type === "hello") {
          setConnected(true);
          setStatus(message.status);
          retry = 1000;
          heartbeat = window.setInterval(() => ws.send(JSON.stringify({ type: "heartbeat" })), 20000);
        } else if (message.type === "presence") {
          setStatus(message.status);
          // The pop of a finished call stays through wrap-up, then goes once the agent moves on.
          if (message.status !== "wrap_up") setPop((current) => (current?.ended ? null : current));
        } else if (message.type === "screen_pop") {
          setPop(message);
        } else if (message.type === "call_ended") {
          setPop((current) => (current && current.call_id === message.call_id ? { ...current, ended: true } : current));
          setNote("Call ended. Wrap-up time has started.");
        } else if (message.type === "missed_call") {
          setNote(message.message);
        }
      };
      ws.onclose = () => {
        setConnected(false);
        window.clearInterval(heartbeat);
        if (!stopped && getToken()) {
          window.setTimeout(open, retry);
          retry = Math.min(retry * 2, 30000);
        }
      };
    }

    open();
    const unsubscribe = onTokenChange(() => {
      const ws = socket.current;
      if (ws?.readyState === WebSocket.OPEN && getToken()) ws.send(JSON.stringify({ type: "token", token: getToken() }));
    });
    return () => {
      stopped = true;
      unsubscribe();
      window.clearInterval(heartbeat);
      socket.current?.close();
    };
  }, []);

  const send = (next: "available" | "away") => socket.current?.send(JSON.stringify({ type: "status", status: next }));

  return (
    <div className="console">
      <span className="console-label">Your call status</span>
      <div className="console-status">
        <span className={`dot ${connected ? status : "offline"}`} aria-hidden="true" />
        <span>{connected ? LABELS[status] ?? status : "Connecting…"}</span>
      </div>
      {connected && (status === "available" ? (
        <button className="console-btn" onClick={() => send("away")}>Go away</button>
      ) : status !== "busy" && (
        <button className="console-btn go" onClick={() => send("available")}>{status === "wrap_up" ? "End wrap-up" : "Go available"}</button>
      ))}
      {note && <p className="console-note" role="status">{note} <button className="link" onClick={() => setNote(undefined)}>Dismiss</button></p>}
      {pop && (
        <div className={pop.ended ? "pop ended" : "pop"} role="alert">
          <div className="pop-head">
            {pop.ended
              ? <strong><PhoneOff aria-hidden="true" />Call ended · {pop.phone_masked}</strong>
              : <strong><PhoneIncoming aria-hidden="true" />Call from {pop.phone_masked}</strong>}
            <button className="link" onClick={() => setPop(null)} aria-label="Close">Close</button>
          </div>
          {pop.ivr_choice && <p className="muted">IVR option {pop.ivr_choice}</p>}
          {pop.patients.length === 0 ? <p>No patient is linked to this number.</p> : (
            <ul>
              {pop.patients.map((p) => (
                <li key={p.id}>
                  <Link to={`/patients/${p.id}`} onClick={() => setPop(null)}>{p.name}</Link>
                  <span className="mono"> {p.mrn}</span>
                  {p.next_appointment && <span className="muted"> · next visit {new Date(p.next_appointment.starts_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" })}</span>}
                </li>
              ))}
            </ul>
          )}
          {pop.patients.length > 1 && <p className="muted small-text">Several patients share this number. Confirm who is calling.</p>}
        </div>
      )}
    </div>
  );
}
