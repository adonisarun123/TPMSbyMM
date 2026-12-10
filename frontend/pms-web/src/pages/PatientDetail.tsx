import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  api, ApiError, CallRow, DataRequestKind, dateOf, dateTimeOf, errorText, PatientDetail as Detail, SendOptions,
  timeOf, TimelineItem,
} from "../api";
import {
  CalendarPlus, FileLock, GitMerge, History, MessageSquareText, PhoneOff, Send, ShieldAlert, UserPen,
} from "lucide-react";
import { signInAgain } from "../auth";
import { Alert, Empty, SectionHead } from "../ui";
import SlotPicker from "./SlotPicker";
import { ageOf, initials } from "../people";
import { KIND_NAMES } from "./DataRequests";
import { PURPOSE_NAMES } from "./Templates";

const CHANNELS = ["whatsapp", "sms", "voice"] as const;
const CHANNEL_NAMES: Record<string, string> = { whatsapp: "WhatsApp", sms: "SMS", voice: "Phone call" };
// Each purpose is consented to separately, per channel.
const CONSENT_ROWS = [
  ...CHANNELS.map((channel) => ({ channel, purpose: "appointment_reminders", label: `${CHANNEL_NAMES[channel]} reminders` })),
  { channel: "whatsapp", purpose: "follow_up_care", label: "WhatsApp follow-ups after visits" },
  { channel: "sms", purpose: "follow_up_care", label: "SMS follow-ups after visits" },
];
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
  const [panel, setPanel] = useState<"correct" | "request" | "send">();
  const [patient, setPatient] = useState<Detail>();
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [calls, setCalls] = useState<CallRow[]>([]);
  const [restricted, setRestricted] = useState(false);
  const [accessEnded, setAccessEnded] = useState(false);
  const [accessEnd, setAccessEnd] = useState<number>(); // break-glass access ends then, by this screen's clock
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [booking, setBooking] = useState(false);
  const [contactId, setContactId] = useState("");
  const [playing, setPlaying] = useState<{ callId: string; url: string }>();

  const load = useCallback(() => {
    Promise.all([api.patient(id), api.timeline(id), api.patientCalls(id)])
      .then(([p, t, c]) => {
        setRestricted(false);
        setAccessEnd(p.access_seconds_left == null ? undefined : Date.now() + p.access_seconds_left * 1000);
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
  useEffect(() => setAccessEnded(false), [id]);
  // When break-glass access runs out, reload: the record is refused and the restricted screen comes back.
  const accessRanOut = useCallback(() => { setAccessEnded(true); load(); }, [load]);

  async function act(action: () => Promise<unknown>, done?: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  async function play(callId: string) {
    setError(undefined);
    try { setPlaying({ callId, url: (await api.playRecording(callId)).url }); } catch (e) { setError(errorText(e)); }
  }

  if (restricted) return <BreakGlass patientId={id} ended={accessEnded} onGranted={() => { setAccessEnded(false); load(); }} />;
  if (!patient) return <section>{error ? <Alert>{error}</Alert> : <p className="muted">Loading…</p>}</section>;

  return (
    <section>
      <header className="page-head profile">
        <div className="profile-id">
          <span className="avatar lg" aria-hidden="true">{initials(patient.full_name)}</span>
          <div>
            <h1>{patient.full_name}</h1>
            <p className="meta">
              <span className="tag mono">{patient.mrn}</span>
              {patient.date_of_birth && <span className="tag">Born {dateOf(patient.date_of_birth)} · {ageOf(patient.date_of_birth)}</span>}
              <span className="tag">{SEX_LABELS[patient.sex] ?? patient.sex}</span>
              <span className="tag">Messages in {patient.preferred_language === "hi" ? "Hindi" : "English"}</span>
            </p>
          </div>
        </div>
        <div className="row-actions">
          <button className="secondary" onClick={() => setPanel("send")}><Send aria-hidden="true" />Send message</button>
          {canCorrect && <button className="secondary" onClick={() => setPanel("correct")}><UserPen aria-hidden="true" />Correct details</button>}
          {canCorrect && <button className="secondary" onClick={() => setPanel("request")}><FileLock aria-hidden="true" />Log data request</button>}
          {canMerge && <button className="secondary" onClick={() => setMerging(true)}><GitMerge aria-hidden="true" />Merge duplicate</button>}
          {canManage && <button className="primary" onClick={() => setBooking(true)}><CalendarPlus aria-hidden="true" />Book appointment</button>}
        </div>
      </header>
      {accessEnd !== undefined && <AccessNotice end={accessEnd} onEnded={accessRanOut} />}
      {merging && <MergePanel patientId={patient.id} patientName={`${patient.full_name} (${patient.mrn})`} onClose={() => setMerging(false)}
        onMerged={(keptId) => { setMerging(false); navigate(`/patients/${keptId}`); }} />}
      {error && <Alert>{error}</Alert>}
      {notice && <Alert tone="ok">{notice}</Alert>}

      {panel === "send" && <SendPanel patient={patient} onClose={() => setPanel(undefined)}
        onSent={(text) => { setPanel(undefined); setNotice(text); load(); }} />}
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

      <SectionHead title="Phone numbers and consent" count={patient.contacts.length} />
      <div className="cards">
        {patient.contacts.map((c) => {
          const granted = (channel: string, purpose: string) =>
            c.consents.some((x) => x.channel === channel && x.purpose === purpose && x.action === "granted");
          return (
            <div className="contact" key={c.contact_point_id}>
              <div className="contact-head">
                <span className="mono">{c.phone_masked}</span>
                <span className="muted">{c.relation}{c.is_primary ? " · primary" : ""}{c.verified ? " · verified" : ""}</span>
              </div>
              {canCall && (
                <button className="small" aria-label={`Call ${c.phone_masked}`} onClick={() => act(() => api.startCall(patient.id, c.contact_point_id),
                  "Calling your phone first. Pick up and you'll be connected to the patient.")}>Call</button>
              )}
              {CONSENT_ROWS.map(({ channel, purpose, label }) => (
                <div className="consent-row" key={`${channel}-${purpose}`}>
                  <span>{label}</span>
                  <span className={granted(channel, purpose) ? "chip confirmed" : "chip cancelled"}>{granted(channel, purpose) ? "on" : "off"}</span>
                  {canManage && (
                    <button className="small"
                      aria-label={`${granted(channel, purpose) ? "Withdraw" : "Record"} consent: ${label}, ${c.phone_masked}`}
                      onClick={() => act(() => api.recordConsent(patient.id, {
                        contact_point_id: c.contact_point_id, channel, purpose,
                        action: granted(channel, purpose) ? "withdrawn" : "granted", source: "phone",
                      }), granted(channel, purpose) ? `Consent withdrawn: ${label}.` : `Consent recorded: ${label}.`)}>
                      {granted(channel, purpose) ? "Withdraw" : "Record consent"}</button>
                  )}
                </div>
              ))}
            </div>
          );
        })}
      </div>

      <SectionHead title="Calls" count={calls.length} />
      {calls.length === 0 ? <Empty icon={PhoneOff} title="No calls yet" /> : (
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
                  {c.recording_expired && (
                    <span className="muted small-text" title="Recordings are deleted after the retention period">
                      Recording deleted (retention period)
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <SectionHead title="Timeline" />
      {timeline.length === 0 ? <Empty icon={History} title="Nothing yet" /> : (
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
      {error && <Alert>{error}</Alert>}
      <div className="form-grid">
        <label>Full name<input value={fullName} maxLength={120} onChange={(e) => setFullName(e.target.value)} /></label>
        <label>Date of birth<input type="date" value={dob} onChange={(e) => setDob(e.target.value)} /></label>
        <label>Sex
          <select value={sex} onChange={(e) => setSex(e.target.value)}>
            {["female", "male", "other", "unknown"].map((s) => <option key={s} value={s}>{s === "unknown" ? "Not stated" : SEX_LABELS[s]}</option>)}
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
      {error && <Alert>{error}</Alert>}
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

const SEX_LABELS: Record<string, string> = { female: "Female", male: "Male", other: "Other", unknown: "Sex not stated" };

// A restricted record opened with break-glass access says so, and when the access ends.
function AccessNotice({ end, onEnded }: { end: number; onEnded: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 15000);
    const ended = window.setTimeout(onEnded, Math.max(end - Date.now(), 0) + 1000);
    return () => { window.clearInterval(tick); window.clearTimeout(ended); };
  }, [end, onEnded]);
  const minutes = Math.max(Math.ceil((end - now) / 60000), 0);
  const soon = minutes <= 5;
  return (
    <div className={soon ? "hint warn access-notice" : "hint access-notice"}>
      <ShieldAlert aria-hidden="true" />
      <span>
        <strong>Restricted record, open with emergency access.</strong>{" "}
        Your access ends at {timeOf(new Date(end).toISOString())}, in {minutes === 1 ? "1 minute" : `${minutes} minutes`}. Every view is logged
        and reviewed.
      </span>
      {/* Announced once, when five minutes are left, not on every tick. */}
      <span className="sr-only" role="status">{soon ? "Emergency access ends within five minutes." : ""}</span>
    </div>
  );
}

function BreakGlass({ patientId, ended, onGranted }: { patientId: string; ended: boolean; onGranted: () => void }) {
  const [reason, setReason] = useState(""); // no default: the reason is recorded and reviewed, so it must be chosen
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
        {ended && <p className="hint warn"><ShieldAlert aria-hidden="true" /><span>Your emergency access to this record has ended. Open it again only if you still need it for care.</span></p>}
        <p>This patient's record is restricted. If you need it to care for the patient, you can open it now for 30 minutes.</p>
        <p className="muted">Access is granted straight away, the privacy officer is told immediately, and your use is reviewed afterwards. Every view is logged.</p>
        {error && <Alert>{error}</Alert>}
        <label>Reason
          <select value={reason} required onChange={(e) => setReason(e.target.value)}>
            <option value="" disabled>Choose a reason…</option>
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
            <button className="danger" disabled={!reason || text.trim().length < 5} onClick={submit}>Open record for 30 minutes</button>
          </div>
        )}
      </div>
    </section>
  );
}

type Found = { id: string; mrn: string; full_name: string; date_of_birth: string | null };

function MergePanel({ patientId, patientName, onClose, onMerged }: {
  patientId: string; patientName: string; onClose: () => void; onMerged: (keptId: string) => void;
}) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Found[]>();
  const [keep, setKeep] = useState<Found>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  async function merge() {
    if (!keep) return;
    setError(undefined);
    setBusy(true);
    try { await api.mergePatient(patientId, keep.id); onMerged(keep.id); } catch (err) { setError(errorText(err)); } finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <h2>Merge {patientName} into another record</h2>
      <p className="muted">Use this when the same person has two records. Appointments, messages, calls and phone numbers move to the record you keep. This can't be undone from the PMS.</p>
      {error && <Alert>{error}</Alert>}
      <form className="search" onSubmit={async (e) => {
        e.preventDefault();
        setKeep(undefined);
        try { setResults((await api.searchPatients(q.trim())).filter((r) => r.id !== patientId)); } catch (err) { setError(errorText(err)); }
      }}>
        <input aria-label="Find the record to keep" placeholder="Name, hospital number or mobile number" value={q}
          minLength={2} required onChange={(e) => setQ(e.target.value)} />
        <button className="primary">Find</button>
      </form>
      {results && results.length === 0 && <p className="muted">No other record matches. Try the hospital number.</p>}
      {results && results.length > 0 && (
        <ul className="pick" aria-label="Records to keep">
          {results.map((r) => (
            <li key={r.id}>
              <button type="button" aria-pressed={keep?.id === r.id} className={keep?.id === r.id ? "on" : undefined} onClick={() => setKeep(r)}>
                <span className="avatar sm" aria-hidden="true">{initials(r.full_name)}</span>
                <span className="who-text"><strong>{r.full_name}</strong><span className="mono">{r.mrn}{r.date_of_birth ? ` · born ${dateOf(r.date_of_birth)}` : ""}</span></span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {keep && (
        <p className="hint warn"><GitMerge aria-hidden="true" /><span>
          <strong>{patientName}</strong>'s appointments, messages, calls and phone numbers will move to <strong>{keep.full_name} ({keep.mrn})</strong>,
          and this record will be closed. This can't be undone from the PMS.</span></p>
      )}
      <div className="row-actions">
        {keep && <button className="danger" disabled={busy} onClick={merge}>Merge into {keep.mrn}</button>}
        <button className="secondary" onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}

function SendPanel({ patient, onClose, onSent }: { patient: Detail; onClose: () => void; onSent: (text: string) => void }) {
  const [options, setOptions] = useState<SendOptions>();
  const [contactId, setContactId] = useState("");
  const [key, setKey] = useState("");
  const [channels, setChannels] = useState<string[]>([]);
  const [appointmentId, setAppointmentId] = useState("");
  const [preview, setPreview] = useState<{ channel: string; language: string; text: string }[]>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.sendOptions(patient.id)
      .then((o) => { setOptions(o); setContactId(o.contacts[0]?.contact_point_id ?? ""); })
      .catch((e) => setError(errorText(e)));
  }, [patient.id]);

  const contact = options?.contacts.find((c) => c.contact_point_id === contactId);
  const template = options?.templates.find((t) => t.key === key);
  const agreed = (channel: string) => !!template && !!contact?.consented[template.purpose]?.includes(channel);
  const appointments = (options?.appointments ?? []).filter((a) =>
    template?.purpose === "follow_up_care" ? a.status === "completed" : a.status !== "completed");

  // Start from the channels this phone agreed to; WhatsApp first.
  useEffect(() => {
    setChannels(template ? template.channels.filter(agreed).slice(0, 1) : []);
    setAppointmentId(template?.needs_appointment && appointments.length === 1 ? appointments[0].id : "");
  }, [key, contactId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setPreview(undefined); setError(undefined); }, [key, contactId, channels, appointmentId]);

  const request = () => ({
    patient_id: patient.id, contact_point_id: contactId, template_key: key, channels,
    appointment_id: template?.needs_appointment ? appointmentId || null : null,
  });
  const ready = !!template && channels.length > 0 && (!template.needs_appointment || !!appointmentId);

  async function run(step: "preview" | "send") {
    setError(undefined);
    setBusy(true);
    try {
      if (step === "preview") setPreview(await api.previewMessage(request()));
      else {
        const sent = await api.sendMessage(request());
        const ok = sent.filter((m) => m.status !== "failed").map((m) => CHANNEL_NAMES[m.channel]);
        const failed = sent.filter((m) => m.status === "failed").map((m) => `${CHANNEL_NAMES[m.channel]} (${m.error_code})`);
        onSent([ok.length ? `Sent by ${ok.join(" and ")}.` : "", failed.length ? `Not accepted: ${failed.join(", ")}.` : ""].join(" ").trim());
      }
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  const channelOrder = ["whatsapp", "sms"].filter((ch) => template?.channels.includes(ch));
  return (
    <div className="panel">
      <h2>Send a message</h2>
      <p className="muted">Only approved templates. The system fills in every value, so nothing typed here reaches the patient.</p>
      {error && <Alert>{error}</Alert>}
      {!options ? <p className="muted">Loading…</p> : options.templates.length === 0 ? (
        <Empty icon={MessageSquareText} title="There are no messages your role can send" />
      ) : (
        <>
          <div className="grid-form">
            <label>To
              <select value={contactId} onChange={(e) => setContactId(e.target.value)}>
                {options.contacts.map((c) => <option key={c.contact_point_id} value={c.contact_point_id}>{c.phone_masked} ({c.relation})</option>)}
              </select>
            </label>
            <label>Message
              <select value={key} onChange={(e) => setKey(e.target.value)}>
                <option value="">Choose…</option>
                {options.templates.map((t) => <option key={t.key} value={t.key}>{t.description ?? t.key.replace(/_/g, " ")}</option>)}
              </select>
            </label>
            {template?.needs_appointment && (
              <label>About
                <select value={appointmentId} onChange={(e) => setAppointmentId(e.target.value)}>
                  <option value="">{appointments.length ? "Choose the appointment…" : template.purpose === "follow_up_care" ? "No visits in the last 30 days" : "No upcoming appointments"}</option>
                  {appointments.map((a) => <option key={a.id} value={a.id}>{dateTimeOf(a.starts_at)} · {a.doctor_name}</option>)}
                </select>
              </label>
            )}
          </div>
          {template && (
            <fieldset className="checks">
              <legend>Send by ({PURPOSE_NAMES[template.purpose] ?? template.purpose})</legend>
              {channelOrder.map((ch) => (
                <label key={ch} className="check">
                  <input type="checkbox" disabled={!agreed(ch)} checked={channels.includes(ch)}
                    onChange={(e) => setChannels(e.target.checked ? [...channels, ch] : channels.filter((x) => x !== ch))} />
                  <span>{CHANNEL_NAMES[ch]}{!agreed(ch) && <span className="muted"> (this phone hasn't agreed)</span>}</span>
                </label>
              ))}
            </fieldset>
          )}
          {preview?.map((p) => (
            <div key={p.channel}>
              <span className="preview-label">{CHANNEL_NAMES[p.channel]}, {p.language === "hi" ? "Hindi" : "English"}</span>
              <p className="preview">{p.text}</p>
            </div>
          ))}
          <div className="row-actions">
            {preview
              ? <button className="primary" disabled={busy} onClick={() => run("send")}>Send now</button>
              : <button className="secondary" disabled={!ready || busy} onClick={() => run("preview")}>Preview</button>}
            <button className="link" onClick={onClose}>Close</button>
          </div>
        </>
      )}
    </div>
  );
}
