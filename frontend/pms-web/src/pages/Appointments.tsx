import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Appointment, errorText, timeOf, today } from "../api";
import SlotPicker from "./SlotPicker";

export default function Appointments({ canManage, canRecord }: { canManage: boolean; canRecord: boolean }) {
  const [day, setDay] = useState(today());
  const [rows, setRows] = useState<Appointment[]>([]);
  const [error, setError] = useState<string>();
  const [cancelling, setCancelling] = useState<string>();
  const [reason, setReason] = useState("");
  const [moving, setMoving] = useState<Appointment>();

  const load = useCallback(() => {
    api.appointments(day).then(setRows).catch((e) => setError(errorText(e)));
  }, [day]);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>) {
    setError(undefined);
    try { await action(); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Appointments</h1>
        <input type="date" aria-label="Day" value={day} onChange={(e) => setDay(e.target.value)} />
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      {rows.length === 0 ? <p className="empty">No appointments on this day.</p> : (
        <table className="table">
          <thead>
            <tr><th>Time</th><th>Patient</th><th>Doctor</th><th>Status</th><th>Source</th>{(canManage || canRecord) && <th />}</tr>
          </thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.id}>
                <td className="num">{timeOf(a.starts_at)}</td>
                <td><Link to={`/patients/${a.patient_id}`}>{a.patient_name}</Link><span className="sub">{a.mrn} · {a.contact_masked}</span></td>
                <td>{a.restricted ? <span className="chip restricted-chip">Restricted</span>
                  : <>{a.doctor_name}<span className="sub">{a.department_name}</span></>}</td>
                <td><span className={`chip ${a.status}`}>{a.status.replace("_", " ")}</span></td>
                <td className="muted">{a.source}</td>
                {(canManage || canRecord) && (
                  <td className="actions">
                    {canRecord && (a.status === "booked" || a.status === "confirmed") && day <= today() && (
                      <>
                        <button className="small" onClick={() => act(() => api.recordOutcome(a.id, "attended"))}>Attended</button>
                        {new Date(a.starts_at) <= new Date() && (
                          <button className="small" onClick={() => act(() => api.recordOutcome(a.id, "no_show"))}>No-show</button>
                        )}
                      </>
                    )}
                    {canManage && a.status === "booked" && <button className="small" onClick={() => act(() => api.confirm(a.id))}>Confirm</button>}
                    {canManage && (a.status === "booked" || a.status === "confirmed") && (
                      <>
                        {a.doctor_id && <button className="small" onClick={() => setMoving(a)}>Reschedule</button>}
                        <button className="small" onClick={() => { setCancelling(a.id); setReason(""); }}>Cancel</button>
                      </>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {cancelling && (
        <div className="panel">
          <h2>Cancel appointment</h2>
          <label>Reason
            <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="e.g. patient called to cancel" />
          </label>
          <div className="row-actions">
            <button className="danger" disabled={reason.trim().length < 2}
              onClick={() => act(async () => { await api.cancel(cancelling, reason); setCancelling(undefined); })}>Cancel appointment</button>
            <button className="link" onClick={() => setCancelling(undefined)}>Keep it</button>
          </div>
        </div>
      )}

      {moving?.doctor_id && (
        <div className="panel">
          <h2>Reschedule {moving.patient_name}</h2>
          <p className="muted">Same doctor: {moving.doctor_name}. Reminders are re-planned for the new time.</p>
          <SlotPicker fixedDoctorId={moving.doctor_id}
            onPick={(_, slot) => act(async () => { await api.reschedule(moving.id, slot.starts_at); setMoving(undefined); })} />
          <button className="link" onClick={() => setMoving(undefined)}>Close</button>
        </div>
      )}
    </section>
  );
}
