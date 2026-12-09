import { useEffect, useState } from "react";
import { Headset } from "lucide-react";
import { api, errorText, PresenceRow, timeOf } from "../api";
import { initials } from "../people";
import { Alert, Empty, PageHead, Stats, type Stat } from "../ui";

const STATUSES: { key: string; label: string; tone: Stat["tone"] }[] = [
  { key: "available", label: "Available", tone: "ok" },
  { key: "busy", label: "On a call", tone: "danger" },
  { key: "wrap_up", label: "Wrap-up", tone: "warn" },
  { key: "away", label: "Away", tone: "muted" },
  { key: "offline", label: "Offline", tone: "muted" },
];
const LABELS = Object.fromEntries(STATUSES.map((s) => [s.key, s.label]));
const ORDER = Object.fromEntries(STATUSES.map((s, i) => [s.key, i]));

export default function Presence() {
  const [rows, setRows] = useState<PresenceRow[]>();
  const [updated, setUpdated] = useState<string>();
  const [error, setError] = useState<string>();

  useEffect(() => {
    const load = () => api.presence()
      .then((r) => { setRows(r); setUpdated(new Date().toISOString()); setError(undefined); })
      .catch((e) => setError(errorText(e)));
    load();
    const timer = window.setInterval(load, 10000);
    return () => window.clearInterval(timer);
  }, []);

  const list = [...(rows ?? [])].sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9) || a.name.localeCompare(b.name));
  const count = (status: string) => list.filter((r) => r.status === status).length;
  return (
    <section>
      <PageHead title="Agents" description="Who can take calls right now. Exotel offers calls only to available agents.">
        <span className="live" role="status"><span className="live-dot" aria-hidden="true" />Live{updated && ` · updated ${timeOf(updated)}`}</span>
      </PageHead>
      <Stats label="Agents by status" items={STATUSES.map((s) => ({ label: s.label, value: count(s.key), tone: s.tone }))} />
      {error && <Alert>{error}</Alert>}
      {rows && list.length === 0 ? (
        <Empty icon={Headset} title="No agents yet">Agents and supervisors appear here once an admin adds them.</Empty>
      ) : list.length > 0 && (
        <table className="table">
          <thead><tr><th>Agent</th><th>Status</th><th>Last heartbeat</th></tr></thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.staff_id}>
                <td>
                  <span className="person"><span className="avatar sm" aria-hidden="true">{initials(r.name)}</span><strong>{r.name}</strong></span>
                </td>
                <td><span className={`status ${r.status}`}><span className={`dot ${r.status}`} aria-hidden="true" />{LABELS[r.status] ?? r.status}</span></td>
                <td className="muted">{r.last_seen ? timeOf(r.last_seen) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
