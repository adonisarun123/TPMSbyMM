import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CalendarClock, Check, PhoneMissed, PhoneOff, RefreshCw, type LucideIcon } from "lucide-react";
import { api, CallTask, dateTimeOf, errorText } from "../api";
import { initials } from "../people";
import { Alert, Empty, PageHead, Stats } from "../ui";

const REASONS: Record<string, { label: string; icon: LucideIcon; tone: string }> = {
  reminder_unreached: { label: "Reminder not delivered", icon: PhoneMissed, tone: "warn" },
  reschedule_request: { label: "Asked to reschedule", icon: CalendarClock, tone: "info" },
};

export default function CallList() {
  const [tasks, setTasks] = useState<CallTask[]>();
  const [error, setError] = useState<string>();
  const [closing, setClosing] = useState<string>();
  const load = useCallback(() => {
    setError(undefined);
    api.callTasks().then(setTasks).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function done(id: string) {
    setClosing(id);
    setError(undefined);
    try { await api.closeCallTask(id); load(); } catch (e) { setError(errorText(e)); } finally { setClosing(undefined); }
  }

  const rows = tasks ?? [];
  const byReason = (reason: string) => rows.filter((t) => t.reason === reason).length;
  return (
    <section>
      <PageHead title="Call list" description="Patients the system could not reach, or who asked for a call back. Oldest first.">
        <button className="secondary" onClick={load}><RefreshCw aria-hidden="true" />Refresh</button>
      </PageHead>
      <Stats label="Calls to make" items={[
        { label: "To call", value: rows.length },
        { label: "Reminder not delivered", value: byReason("reminder_unreached"), tone: "warn" },
        { label: "Asked to reschedule", value: byReason("reschedule_request"), tone: "info" },
      ]} />
      {error && <Alert>{error}</Alert>}
      {tasks && rows.length === 0 ? (
        <Empty icon={PhoneOff} title="Nobody to call right now">Patients appear here when a reminder can't be delivered or they ask for a call.</Empty>
      ) : rows.length > 0 && (
        <table className="table">
          <thead><tr><th>Patient</th><th>Why</th><th>Appointment</th><th>Added</th><th><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {rows.map((t) => {
              const reason = REASONS[t.reason];
              const Icon = reason?.icon ?? PhoneMissed;
              return (
                <tr key={t.id}>
                  <td>
                    <span className="person">
                      <span className="avatar sm" aria-hidden="true">{initials(t.patient_name)}</span>
                      <span><Link to={`/patients/${t.patient_id}`}>{t.patient_name}</Link><span className="sub mono">{t.mrn}</span></span>
                    </span>
                  </td>
                  <td><span className={`badge ${reason?.tone ?? ""}`}><Icon aria-hidden="true" />{reason?.label ?? t.reason}</span></td>
                  <td>{t.appointment
                    ? <>{dateTimeOf(t.appointment.starts_at)}<span className="sub">{t.appointment.doctor_name} · {t.appointment.contact_masked}</span></>
                    : <span className="muted">No appointment</span>}</td>
                  <td className="muted">{dateTimeOf(t.created_at)}</td>
                  <td className="actions">
                    <button className="small" disabled={closing === t.id} onClick={() => done(t.id)}
                      aria-label={`Mark the call to ${t.patient_name} done`}><Check aria-hidden="true" />Done</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
