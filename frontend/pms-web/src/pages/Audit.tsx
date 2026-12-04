import { useCallback, useEffect, useState } from "react";
import { api, AuditEntry, dateTimeOf, errorText } from "../api";

export default function Audit() {
  const [filters, setFilters] = useState({ action: "", patient_id: "", actor_id: "" });
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [error, setError] = useState<string>();
  const load = useCallback(() => { api.audit(filters).then(setRows).catch((e) => setError(errorText(e))); }, [filters]);
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <section>
      <header className="page-head"><h1>Audit log</h1></header>
      <p className="muted">Every change and every view of patient data, newest first. Entries can't be edited; every 5 minutes they are sealed into locked storage.</p>
      <form className="search" onSubmit={(e) => { e.preventDefault(); setError(undefined); load(); }}>
        <input aria-label="Action" placeholder="Action, e.g. patient.viewed" value={filters.action} onChange={(e) => setFilters({ ...filters, action: e.target.value })} />
        <input aria-label="Patient ID" placeholder="Patient ID" value={filters.patient_id} onChange={(e) => setFilters({ ...filters, patient_id: e.target.value })} />
        <input aria-label="Actor ID" placeholder="Staff ID" value={filters.actor_id} onChange={(e) => setFilters({ ...filters, actor_id: e.target.value })} />
        <button className="primary">Filter</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      <table className="table dense">
        <thead><tr><th>#</th><th>When</th><th>Who</th><th>Action</th><th>On</th><th>IP</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="num">{r.id}</td>
              <td>{dateTimeOf(r.occurred_at)}</td>
              <td>{r.actor_type}<span className="sub mono">{r.actor_id?.slice(0, 8)}</span></td>
              <td className="mono">{r.action}</td>
              <td>{r.entity_type}<span className="sub mono">{r.entity_id?.slice(0, 8)}</span></td>
              <td className="mono">{r.ip ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
