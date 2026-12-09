import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CheckCheck, Clock, Inbox as InboxIcon, RefreshCw, Send } from "lucide-react";
import { api, dateTimeOf, errorText, InboxItem } from "../api";
import { initials } from "../people";
import { Alert, Empty, PageHead } from "../ui";

export default function Inbox() {
  const [items, setItems] = useState<InboxItem[]>();
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const load = useCallback(() => {
    setError(undefined);
    api.inbox().then(setItems).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function act(id: string, action: () => Promise<unknown>) {
    setError(undefined);
    setBusy(id);
    try { await action(); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(undefined); }
  }

  const list = items ?? [];
  return (
    <section>
      <PageHead title="WhatsApp inbox"
        description="Messages from patients that need a person. You can reply freely for 24 hours after the patient's last message.">
        <button className="secondary" onClick={load}><RefreshCw aria-hidden="true" />Refresh</button>
      </PageHead>
      {error && <Alert>{error}</Alert>}
      {items && list.length === 0 ? (
        <Empty icon={InboxIcon} title="The inbox is clear">New messages that need a person will appear here.</Empty>
      ) : list.length > 0 && (
        <>
          <p className="result-count">{list.length} message{list.length === 1 ? "" : "s"} waiting, oldest first</p>
          <ul className="card-list">
            {list.map((m) => {
              const draft = drafts[m.message_id] ?? "";
              const name = m.patient_name ?? "Unknown number";
              return (
                <li key={m.message_id} className="card">
                  <div className="card-head">
                    <div className="msg-head">
                      <span className="avatar" aria-hidden="true">{m.patient_name ? initials(m.patient_name) : "?"}</span>
                      <div className="msg-who">
                        <strong>{m.patient_id ? <Link to={`/patients/${m.patient_id}`}>{name}</Link> : name}</strong>
                        <span className="mono">{m.phone_masked}</span>
                      </div>
                      <span className={`badge ${m.reply_window_open ? "ok" : "warn"}`}>
                        {m.reply_window_open ? "Can reply" : "Reply window closed"}
                      </span>
                      <span className="msg-time"><Clock aria-hidden="true" />{dateTimeOf(m.received_at)}</span>
                    </div>
                  </div>
                  <div className="card-body">
                    <p className="bubble">{m.text ?? (m.button_payload ? `Tapped “${m.button_payload}”` : "(no text)")}</p>
                  </div>
                  <div className="card-foot">
                    {m.reply_window_open ? (
                      <form className="reply" onSubmit={(e) => { e.preventDefault(); act(m.message_id, () => api.reply(m.message_id, draft)); }}>
                        <input aria-label={`Reply to ${name}`} value={draft} maxLength={1000} placeholder="Type a reply"
                          onChange={(e) => setDrafts({ ...drafts, [m.message_id]: e.target.value })} />
                        <button className="primary" disabled={!draft.trim() || busy === m.message_id}><Send aria-hidden="true" />Send</button>
                        <button type="button" className="secondary" disabled={busy === m.message_id}
                          onClick={() => act(m.message_id, () => api.inboxDone(m.message_id))}><CheckCheck aria-hidden="true" />Mark as handled</button>
                      </form>
                    ) : (
                      <div className="window-closed">
                        <Clock aria-hidden="true" />
                        <span>More than 24 hours have passed. You can send the approved follow-up template, which asks the patient to reply.</span>
                        <button className="secondary" disabled={busy === m.message_id}
                          onClick={() => act(m.message_id, () => api.followUp(m.message_id))}><Send aria-hidden="true" />Send follow-up</button>
                        <button className="secondary" disabled={busy === m.message_id}
                          onClick={() => act(m.message_id, () => api.inboxDone(m.message_id))}><CheckCheck aria-hidden="true" />Mark as handled</button>
                      </div>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
