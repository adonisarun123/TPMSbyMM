import { useEffect, useState } from "react";
import { api, errorText, PresenceRow, timeOf } from "../api";

const LABELS: Record<string, string> = {
  available: "Available", busy: "On a call", wrap_up: "Wrap-up", away: "Away", offline: "Offline",
};

export default function Presence() {
  const [rows, setRows] = useState<PresenceRow[]>([]);
  const [error, setError] = useState<string>();

  useEffect(() => {
    const load = () => api.presence().then(setRows).catch((e) => setError(errorText(e)));
    load();
    const timer = window.setInterval(load, 10000);
    return () => window.clearInterval(timer);
  }, []);

  const counts = rows.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.status]: (acc[r.status] ?? 0) + 1 }), {});
  return (
    <section>
      <header className="page-head"><h1>Agents</h1></header>
      <p className="muted">Live status, refreshed every 10 seconds. Exotel offers calls only to available agents.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="counts">
        {Object.keys(LABELS).map((s) => <span key={s} className={`count ${s}`}>{LABELS[s]}: {counts[s] ?? 0}</span>)}
      </p>
      <table className="table">
        <thead><tr><th>Agent</th><th>Status</th><th>Last heartbeat</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.staff_id}>
              <td>{r.name}</td>
              <td><span className={`status ${r.status}`}><span className={`dot ${r.status}`} aria-hidden="true" />{LABELS[r.status] ?? r.status}</span></td>
              <td className="muted">{r.last_seen ? timeOf(r.last_seen) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
