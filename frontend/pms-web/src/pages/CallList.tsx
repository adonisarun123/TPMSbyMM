import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, CallTask, dateTimeOf, errorText } from "../api";

const REASONS: Record<string, string> = {
  reminder_unreached: "Reminder could not be delivered",
  reschedule_request: "Asked to reschedule",
};

export default function CallList() {
  const [tasks, setTasks] = useState<CallTask[]>([]);
  const [error, setError] = useState<string>();
  const load = useCallback(() => { api.callTasks().then(setTasks).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);

  return (
    <section>
      <header className="page-head"><h1>Call list</h1><button className="secondary" onClick={load}>Refresh</button></header>
      <p className="muted">Patients the platform could not reach, or who asked for a call.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {tasks.length === 0 ? <p className="empty">Nobody to call right now.</p> : (
        <table className="table">
          <thead><tr><th>Patient</th><th>Reason</th><th>Appointment</th><th>Added</th><th /></tr></thead>
          <tbody>
            {tasks.map((t) => (
              <tr key={t.id}>
                <td><Link to={`/patients/${t.patient_id}`}>{t.patient_name}</Link><span className="sub mono">{t.mrn}</span></td>
                <td>{REASONS[t.reason] ?? t.reason}</td>
                <td>{t.appointment ? <>{dateTimeOf(t.appointment.starts_at)}<span className="sub">{t.appointment.doctor_name} · {t.appointment.contact_masked}</span></> : "—"}</td>
                <td className="muted">{dateTimeOf(t.created_at)}</td>
                <td className="actions">
                  <button className="small" onClick={async () => {
                    try { await api.closeCallTask(t.id); load(); } catch (e) { setError(errorText(e)); }
                  }}>Done</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
