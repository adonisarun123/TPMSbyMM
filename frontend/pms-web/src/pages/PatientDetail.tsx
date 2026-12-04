import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, dateOf, dateTimeOf, errorText, PatientDetail as Detail, TimelineItem } from "../api";
import SlotPicker from "./SlotPicker";

const CHANNELS = ["whatsapp", "sms"] as const;

export default function PatientDetail({ canManage }: { canManage: boolean }) {
  const { id = "" } = useParams();
  const [patient, setPatient] = useState<Detail>();
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [booking, setBooking] = useState(false);
  const [contactId, setContactId] = useState("");

  const load = useCallback(() => {
    Promise.all([api.patient(id), api.timeline(id)])
      .then(([p, t]) => { setPatient(p); setTimeline(t); setContactId((c) => c || p.contacts[0]?.contact_point_id || ""); })
      .catch((e) => setError(errorText(e)));
  }, [id]);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, done?: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  if (!patient) return <section>{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</section>;

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>{patient.full_name}</h1>
          <p className="muted">
            <span className="mono">{patient.mrn}</span>
            {patient.date_of_birth && ` · born ${dateOf(patient.date_of_birth)}`} · {patient.sex} · messages in {patient.preferred_language === "hi" ? "Hindi" : "English"}
          </p>
        </div>
        {canManage && <button className="primary" onClick={() => setBooking(true)}>Book appointment</button>}
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="ok" role="status">{notice}</p>}

      {booking && (
        <div className="panel">
          <h2>Book appointment</h2>
          <label>Send reminders to
            <select value={contactId} onChange={(e) => setContactId(e.target.value)}>
              {patient.contacts.map((c) => <option key={c.contact_point_id} value={c.contact_point_id}>{c.phone_masked} ({c.relation})</option>)}
            </select>
          </label>
          <SlotPicker onPick={(doctorId, slot) => act(async () => {
            await api.book({ patient_id: patient.id, contact_point_id: contactId, doctor_id: doctorId, starts_at: slot.starts_at });
            setBooking(false);
          }, `Booked for ${dateTimeOf(slot.starts_at)}.`)} />
          <button className="link" onClick={() => setBooking(false)}>Close</button>
        </div>
      )}

      <h2>Phone numbers and reminder consent</h2>
      <div className="cards">
        {patient.contacts.map((c) => {
          const granted = (channel: string) =>
            c.consents.some((x) => x.channel === channel && x.purpose === "appointment_reminders" && x.action === "granted");
          return (
            <div className="contact" key={c.contact_point_id}>
              <div className="contact-head">
                <span className="mono">{c.phone_masked}</span>
                <span className="muted">{c.relation}{c.is_primary ? " · primary" : ""}{c.verified ? " · verified" : ""}</span>
              </div>
              {CHANNELS.map((channel) => (
                <div className="consent-row" key={channel}>
                  <span>{channel === "sms" ? "SMS" : "WhatsApp"} reminders</span>
                  <span className={granted(channel) ? "chip confirmed" : "chip cancelled"}>{granted(channel) ? "on" : "off"}</span>
                  {canManage && (
                    <button className="small" onClick={() => act(() => api.recordConsent(patient.id, {
                      contact_point_id: c.contact_point_id, channel, purpose: "appointment_reminders",
                      action: granted(channel) ? "withdrawn" : "granted", source: "phone",
                    }), "Consent recorded.")}>{granted(channel) ? "Withdraw" : "Record consent"}</button>
                  )}
                </div>
              ))}
            </div>
          );
        })}
      </div>

      <h2>Timeline</h2>
      {timeline.length === 0 ? <p className="empty">Nothing yet.</p> : (
        <ol className="timeline">
          {timeline.map((item, i) => (
            <li key={i} className={`tl-${item.kind}`}>
              <span className="when">{dateTimeOf(item.at)}</span>
              <span>{item.summary}</span>
              {typeof item.details.text === "string" && <q>{item.details.text}</q>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
