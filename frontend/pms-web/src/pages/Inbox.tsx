import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, dateTimeOf, errorText, InboxItem } from "../api";

export default function Inbox() {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [error, setError] = useState<string>();
  const load = useCallback(() => { api.inbox().then(setItems).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>) {
    setError(undefined);
    try { await action(); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <header className="page-head"><h1>WhatsApp inbox</h1><button className="secondary" onClick={load}>Refresh</button></header>
      <p className="muted">Messages from patients that need a person. You can reply freely for 24 hours after the patient's last message.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {items.length === 0 ? <p className="empty">The inbox is clear.</p> : (
        <ul className="inbox">
          {items.map((m) => (
            <li key={m.message_id}>
              <div className="inbox-head">
                <strong>{m.patient_id ? <Link to={`/patients/${m.patient_id}`}>{m.patient_name}</Link> : "Unlinked number"}</strong>
                <span className="mono muted">{m.phone_masked}</span>
                <span className="muted">{dateTimeOf(m.received_at)}</span>
              </div>
              <p className="bubble">{m.text ?? (m.button_payload ? `Tapped “${m.button_payload}”` : "(no text)")}</p>
              {m.reply_window_open ? (
                <form className="reply" onSubmit={(e) => {
                  e.preventDefault();
                  act(() => api.reply(m.message_id, drafts[m.message_id] ?? ""));
                }}>
                  <input aria-label="Reply" value={drafts[m.message_id] ?? ""} maxLength={1000}
                    onChange={(e) => setDrafts({ ...drafts, [m.message_id]: e.target.value })} placeholder="Type a reply" />
                  <button className="primary" disabled={!(drafts[m.message_id] ?? "").trim()}>Send</button>
                </form>
              ) : (
                <div className="row-actions">
                  <span className="muted small-text">The 24-hour window has closed. You can send the approved follow-up template, which asks the patient to reply.</span>
                  <button className="secondary" onClick={() => act(() => api.followUp(m.message_id))}>Send follow-up</button>
                </div>
              )}
              <button className="link" onClick={() => act(() => api.inboxDone(m.message_id))}>Mark as handled</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
