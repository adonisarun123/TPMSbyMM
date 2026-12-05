import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  api, ApiError, CallRow, DataRequestKind, dateOf, dateTimeOf, errorText, PatientDetail as Detail, TimelineItem,
} from "../api";
import { signInAgain } from "../auth";
import SlotPicker from "./SlotPicker";
import { KIND_NAMES } from "./DataRequests";

const CHANNELS = ["whatsapp", "sms", "voice"] as const;
const CHANNEL_NAMES: Record<string, string> = { whatsapp: "WhatsApp", sms: "SMS", voice: "Phone call" };
const REASONS: Record<string, string> = {
  emergency_treatment: "Emergency treatment",
  patient_on_line: "Patient is on the line asking for help",
  clinical_handover: "Clinical handover",
  other: "Other",
};

type Props = { canManage: boolean; canCall: boolean; canPlay: boolean; canMerge: boolean; canCorrect: boolean };

export default function PatientDetail({ canManage, canCall, canPlay, canMerge, canCorrect }: Props) {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [merging, setMerging] = useState(false);
  const [panel, setPanel] = useState<"correct" | "request">();
  const [patient, setPatient] = useState<Detail>();
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [calls, setCalls] = useState<CallRow[]>([]);
  const [restricted, setRestricted] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [booking, setBooking] = useState(false);
  const [contactId, setContactId] = useState("");
  const [playing, setPlaying] = useState<{ callId: string; url: string }>();

  const load = useCallback(() => {
    Promise.all([api.patient(id), api.timeline(id), api.patientCalls(id)])
      .then(([p, t, c]) => {
        setRestricted(false);
        setPatient(p);
        setTimeline(t);
        setCalls(c);
        setContactId((current) => current || p.contacts[0]?.contact_point_id || "");
      })
      .catch((e) => {
        if (e instanceof ApiError && e.code === "restricted_record") setRestricted(true);
        else if (e instanceof ApiError && e.code === "merged") {
          // This record was merged into another one; go to the record that was kept.
          const kept = e.message.match(/[0-9a-f-]{36}/)?.[0];
          if (kept) navigate(`/patients/${kept}`, { replace: true });
        } else setError(errorText(e));
      });
  }, [id, navigate]);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, done?: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  async function play(callId: string) {
    setError(undefined);
    try { setPlaying({ callId, url: (await api.playRecording(callId)).url }); } catch (e) { setError(errorText(e)); }
  }

  if (restricted) return <BreakGlass patientId={id} onGranted={load} />;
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
        <div className="row-actions">
          {canCorrect && <button className="secondary" onClick={() => setPanel("correct")}>Correct details</button>}
          {canCorrect && <button className="secondary" onClick={() => setPanel("request")}>Log data request</button>}
          {canMerge && <button className="secondary" onClick={() => setMerging(true)}>Merge duplicate</button>}
          {canManage && <button className="primary" onClick={() => setBooking(true)}>Book appointment</button>}
        </div>
      </header>
      {merging && <MergePanel patientId={patient.id} patientName={patient.full_name} onClose={() => setMerging(false)}
        onMerged={(keptId) => { setMerging(false); navigate(`/patients/${keptId}`); }} />}
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="ok" role="status">{notice}</p>}

      {panel === "correct" && <CorrectPanel patient={patient} onClose={() => setPanel(undefined)}
        onSaved={() => { setPanel(undefined); setNotice("Details corrected."); load(); }} />}
      {panel === "request" && <DataRequestPanel patient={patient} onClose={() => setPanel(undefined)}
        onLogged={(reference) => { setPanel(undefined); setNotice(`Logged as ${reference}. The grievance officer will reply by its due date.`); load(); }} />}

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
              {canCall && (
                <button className="small" onClick={() => act(() => api.startCall(patient.id, c.contact_point_id),
                  "Calling your phone first. Pick up and you'll be connected to the patient.")}>Call</button>
              )}
              {CHANNELS.map((channel) => (
                <div className="consent-row" key={channel}>
                  <span>{CHANNEL_NAMES[channel]} reminders</span>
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

      <h2>Calls</h2>
      {calls.length === 0 ? <p className="empty">No calls yet.</p> : (
        <table className="table">
          <thead><tr><th>When</th><th>Direction</th><th>Status</th><th>Length</th><th>Agent</th><th /></tr></thead>
          <tbody>
            {calls.map((c) => (
              <tr key={c.id}>
                <td>{dateTimeOf(c.started_at)}</td>
                <td>{c.direction}</td>
                <td><span className={`chip ${c.status === "completed" ? "confirmed" : "booked"}`}>{c.status.replace("_", " ")}</span></td>
                <td className="num">{c.duration_seconds != null ? `${Math.floor(c.duration_seconds / 60)}:${String(c.duration_seconds % 60).padStart(2, "0")}` : "—"}</td>
                <td>{c.agent_name ?? "—"}</td>
                <td className="actions">
                  {canPlay && c.has_recording && (
                    playing?.callId === c.id ? (
                      // Each play is logged on the server before this short-lived link is issued.
                      <audio controls autoPlay controlsList="nodownload" src={playing.url}
                        onError={() => setPlaying(undefined)} />
                    ) : <button className="small" onClick={() => play(c.id)}>Play recording</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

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

function CorrectPanel({ patient, onClose, onSaved }: { patient: Detail; onClose: () => void; onSaved: () => void }) {
  const [fullName, setFullName] = useState(patient.full_name);
  const [dob, setDob] = useState(patient.date_of_birth ?? "");
  const [sex, setSex] = useState(patient.sex);
  const [language, setLanguage] = useState(patient.preferred_language);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string>();

  async function save() {
    setError(undefined);
    const body: Record<string, string> = { reason: reason.trim() };
    if (fullName.trim() !== patient.full_name) body.full_name = fullName.trim();
    if (dob && dob !== patient.date_of_birth) body.date_of_birth = dob;
    if (sex !== patient.sex) body.sex = sex;
    if (language !== patient.preferred_language) body.preferred_language = language;
    try { await api.correctPatient(patient.id, body); onSaved(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <div className="panel">
      <h2>Correct details</h2>
      <p className="muted">Only fix mistakes in this patient's own details. The change and its reason are logged.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="form-grid">
        <label>Full name<input value={fullName} maxLength={120} onChange={(e) => setFullName(e.target.value)} /></label>
        <label>Date of birth<input type="date" value={dob} onChange={(e) => setDob(e.target.value)} /></label>
        <label>Sex
          <select value={sex} onChange={(e) => setSex(e.target.value)}>
            {["female", "male", "other", "unknown"].map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label>Messages in
          <select value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="en">English</option>
            <option value="hi">Hindi</option>
          </select>
        </label>
      </div>
      <label>Reason (a data request reference, or what the patient said)
        <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="e.g. DR1004" />
      </label>
      <div className="row-actions">
        <button className="primary" disabled={reason.trim().length < 3} onClick={save}>Save correction</button>
        <button className="link" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

function DataRequestPanel({ patient, onClose, onLogged }: {
  patient: Detail; onClose: () => void; onLogged: (reference: string) => void;
}) {
  const [kind, setKind] = useState<DataRequestKind>("access");
  const [contactId, setContactId] = useState(patient.contacts[0]?.contact_point_id ?? "");
  const [details, setDetails] = useState("");
  const [error, setError] = useState<string>();

  async function save() {
    setError(undefined);
    try {
      const logged = await api.logDataRequest(patient.id, { kind, contact_point_id: contactId, details: details.trim() });
      onLogged(logged.reference);
    } catch (e) { setError(errorText(e)); }
  }

  return (
    <div className="panel">
      <h2>Log a data request</h2>
      <p className="muted">For a patient asking in person or on the phone. The grievance officer decides it; the patient can follow it under "My bookings" on the website with this phone number.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="form-grid">
        <label>The patient wants to
          <select value={kind} onChange={(e) => setKind(e.target.value as DataRequestKind)}>
            {(Object.keys(KIND_NAMES) as DataRequestKind[]).map((k) => <option key={k} value={k}>{KIND_NAMES[k]}</option>)}
          </select>
        </label>
        <label>Reply to
          <select value={contactId} onChange={(e) => setContactId(e.target.value)}>
            {patient.contacts.map((c) => <option key={c.contact_point_id} value={c.contact_point_id}>{c.phone_masked} ({c.relation})</option>)}
          </select>
        </label>
      </div>
      <label>What they asked for, in their words
        <textarea rows={3} maxLength={2000} value={details} onChange={(e) => setDetails(e.target.value)} />
      </label>
      <div className="row-actions">
        <button className="primary" disabled={details.trim().length < 5 || !contactId} onClick={save}>Log request</button>
        <button className="link" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

function BreakGlass({ patientId, onGranted }: { patientId: string; onGranted: () => void }) {
  const [reason, setReason] = useState("emergency_treatment");
  const [text, setText] = useState("");
  const [error, setError] = useState<string>();
  const [needsSignIn, setNeedsSignIn] = useState(false);

  async function submit() {
    setError(undefined);
    try {
      await api.breakGlass(patientId, reason, text);
      onGranted();
    } catch (e) {
      if (e instanceof ApiError && e.code === "reauth_required") setNeedsSignIn(true);
      else setError(errorText(e));
    }
  }

  return (
    <section>
      <div className="panel restricted">
        <h1>Restricted record</h1>
        <p>This patient's record is restricted. If you need it to care for the patient, you can open it now for 30 minutes.</p>
        <p className="muted">Access is granted straight away, the privacy officer is told immediately, and your use is reviewed afterwards. Every view is logged.</p>
        {error && <p className="error" role="alert">{error}</p>}
        <label>Reason
          <select value={reason} onChange={(e) => setReason(e.target.value)}>
            {Object.entries(REASONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>Note
          <input value={text} maxLength={500} onChange={(e) => setText(e.target.value)} placeholder="What do you need it for?" />
        </label>
        {needsSignIn ? (
          <div className="row-actions">
            <span>Confirm it's you by signing in again, then open the record.</span>
            <button className="secondary" onClick={async () => { await signInAgain(); setNeedsSignIn(false); }}>Sign in again</button>
          </div>
        ) : (
          <div className="row-actions">
            <button className="danger" disabled={text.trim().length < 5} onClick={submit}>Open record for 30 minutes</button>
          </div>
        )}
      </div>
    </section>
  );
}

function MergePanel({ patientId, patientName, onClose, onMerged }: {
  patientId: string; patientName: string; onClose: () => void; onMerged: (keptId: string) => void;
}) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<{ id: string; mrn: string; full_name: string; date_of_birth: string | null }[]>([]);
  const [error, setError] = useState<string>();

  return (
    <div className="panel">
      <h2>Merge {patientName} into another record</h2>
      <p className="muted">Use this when the same person has two records. Appointments, messages, calls and phone numbers move to the record you keep. This can't be undone from the PMS.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <form className="search" onSubmit={async (e) => {
        e.preventDefault();
        try { setResults((await api.searchPatients(q.trim())).filter((r) => r.id !== patientId)); } catch (err) { setError(errorText(err)); }
      }}>
        <input aria-label="Find the record to keep" placeholder="Name, hospital number or mobile number" value={q}
          minLength={2} required onChange={(e) => setQ(e.target.value)} />
        <button className="primary">Find</button>
      </form>
      <ul className="pick">
        {results.map((r) => (
          <li key={r.id}>
            <button onClick={async () => {
              try { await api.mergePatient(patientId, r.id); onMerged(r.id); } catch (err) { setError(errorText(err)); }
            }}>
              <strong>Keep {r.full_name}</strong><span className="mono">{r.mrn}{r.date_of_birth ? ` · ${dateOf(r.date_of_birth)}` : ""}</span>
            </button>
          </li>
        ))}
      </ul>
      <button className="link" onClick={onClose}>Close</button>
    </div>
  );
}
