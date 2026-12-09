import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CalendarX2, ChevronLeft, ChevronRight, Clock } from "lucide-react";
import { api, Appointment, DelayDoctor, DelaySent, errorText, timeOf, today } from "../api";
import SlotPicker from "./SlotPicker";

type Props = { canManage: boolean; canRecord: boolean; canDelay: boolean };

export default function Appointments({ canManage, canRecord, canDelay }: Props) {
  const [day, setDay] = useState(today());
  const [rows, setRows] = useState<Appointment[]>([]);
  const [error, setError] = useState<string>();
  const [cancelling, setCancelling] = useState<string>();
  const [reason, setReason] = useState("");
  const [moving, setMoving] = useState<Appointment>();
  const [delaying, setDelaying] = useState(false);

  const load = useCallback(() => {
    api.appointments(day).then(setRows).catch((e) => setError(errorText(e)));
  }, [day]);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>) {
    setError(undefined);
    try { await action(); load(); } catch (e) { setError(errorText(e)); }
  }

  const shift = (days: number) => {
    const d = new Date(`${day}T00:00:00`);
    d.setDate(d.getDate() + days);
    setDay(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`);
  };
  const count = (...statuses: string[]) => rows.filter((a) => statuses.includes(a.status)).length;
  const stats = [
    { label: "Appointments", value: rows.length, tone: "" },
    { label: "To confirm", value: count("booked"), tone: "tone-warn" },
    { label: "Confirmed", value: count("confirmed"), tone: "tone-ok" },
    { label: "Attended", value: count("completed"), tone: "tone-info" },
    { label: "Cancelled or no-show", value: count("cancelled", "no_show"), tone: "tone-danger" },
  ];

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Appointments</h1>
          <p className="muted">The clinic schedule for the chosen day. Times are India Standard Time.</p>
        </div>
        <div className="row-actions">
          {canDelay && <button className="secondary" onClick={() => setDelaying(true)}><Clock aria-hidden="true" />Doctor running late</button>}
          <div className="day-nav">
            <button className="icon-btn" onClick={() => shift(-1)} aria-label="Previous day"><ChevronLeft aria-hidden="true" /></button>
            <input type="date" aria-label="Day" value={day} onChange={(e) => setDay(e.target.value)} />
            <button className="icon-btn" onClick={() => shift(1)} aria-label="Next day"><ChevronRight aria-hidden="true" /></button>
          </div>
          {day !== today() && <button className="secondary" onClick={() => setDay(today())}>Today</button>}
        </div>
      </header>
      <div className="stats" role="list" aria-label="This day at a glance">
        {stats.map((s) => (
          <div key={s.label} className={`stat ${s.tone}`} role="listitem">
            <span className="stat-label">{s.label}</span>
            <span className="stat-value">{s.value}</span>
          </div>
        ))}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      {delaying && <DelayPanel onClose={() => setDelaying(false)} />}
      {rows.length === 0 ? (
        <div className="empty"><CalendarX2 aria-hidden="true" /><strong>No appointments on this day</strong><span>Choose another day, or book from a patient's record.</span></div>
      ) : (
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

const DELAYS = [15, 30, 45, 60, 90, 120];

function DelayPanel({ onClose }: { onClose: () => void }) {
  const [doctors, setDoctors] = useState<DelayDoctor[]>();
  const [choice, setChoice] = useState<{ doctorId: string; start: string }>();
  const [minutes, setMinutes] = useState(30);
  const [result, setResult] = useState<DelaySent>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => { api.delayOverview().then(setDoctors).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);

  const chosen = doctors?.find((d) => d.doctor_id === choice?.doctorId);
  const session = chosen?.sessions.find((s) => s.start === choice?.start);

  async function send() {
    if (!choice) return;
    setError(undefined);
    setBusy(true);
    try { setResult(await api.sendDelay(choice.doctorId, choice.start, minutes)); setChoice(undefined); load(); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <h2>Tell patients the doctor is running late</h2>
      <p className="muted">
        Today only. Goes to everyone whose appointment in that session is still ahead, by WhatsApp or else SMS,
        if their phone agreed to appointment messages. The message gives their time and the delay, never the doctor's name.
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      {result && (
        <p className="ok" role="status">
          Sent to {result.sent} of {result.recipients}.
          {result.not_reached > 0 && ` Couldn't be messaged (no consent, or no message in their language): ${result.not_reached_times.join(", ")}; please phone them.`}
          {result.failed > 0 && ` Not delivered: ${result.failed_times.join(", ")}.`}
        </p>
      )}
      {!doctors ? <p className="muted">Loading…</p> : doctors.length === 0 ? (
        <p className="empty">No appointments still to come today.</p>
      ) : (
        <ul className="sessions">
          {doctors.flatMap((d) => d.sessions.map((s) => {
            const on = choice?.doctorId === d.doctor_id && choice.start === s.start;
            return (
              <li key={`${d.doctor_id}-${s.start}`} className={on ? "on" : undefined}>
                <span>
                  <strong>{d.doctor_name}</strong> <span className="muted">· {d.department_name} · {s.off_schedule ? "outside today's schedule" : `${s.start}–${s.end}`}</span>
                  <span className="sub small-text muted">
                    {s.waiting} still to be seen, {s.reachable} can be messaged
                    {s.last_notice && ` · last notice ${timeOf(s.last_notice.at)} (${s.last_notice.delay_minutes} min, sent to ${s.last_notice.sent})`}
                  </span>
                </span>
                <button className="small" aria-pressed={on} onClick={() => { setResult(undefined); setChoice({ doctorId: d.doctor_id, start: s.start }); }}>
                  {on ? "Chosen" : "Choose"}
                </button>
              </li>
            );
          }))}
        </ul>
      )}
      {doctors && doctors.length > 0 ? <div className="row-actions">
        <label className="inline">Running about
          <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
            {DELAYS.map((m) => <option key={m} value={m}>{m} minutes</option>)}
          </select>
        </label>
        <button className="primary" disabled={!session || session.reachable === 0 || busy} onClick={send}>
          {session ? `Tell ${session.reachable} patient${session.reachable === 1 ? "" : "s"}` : "Choose a session"}
        </button>
        <button className="link" onClick={onClose}>Close</button>
      </div> : <div className="row-actions"><button className="link" onClick={onClose}>Close</button></div>}
    </div>
  );
}
