import { useEffect, useMemo, useState } from "react";
import {
  Baby, Bell, Bone, Brain, CalendarDays, CalendarPlus, CalendarX2, Check, ChevronLeft, ChevronRight, CircleCheck, Clock, Ear, Eye,
  Hand, HeartPulse, Hospital, Languages, ListChecks, ShieldCheck, Siren, Stethoscope, Sun, Sunset, Moon, UserRound, type LucideIcon,
} from "lucide-react";
import {
  api, ApiError, Appointment, ConsentState, DataRequest, DataRequestKind, Department, Doctor, MyData, PhonePatient, Slot,
} from "./api";
import { formatDay, formatTime, Lang, strings, Strings } from "./i18n";

const NOTICE_VERSION = "2026-12-v2"; // v2 adds follow-up messages after a visit
type View = "book" | "manage";
type Step = "department" | "doctor" | "time" | "phone" | "details" | "done";
const STEPS: Step[] = ["department", "doctor", "time", "phone", "details"];

function nextDays(count: number): string[] {
  const days: string[] = [];
  const now = new Date();
  for (let i = 0; i < count; i++) {
    const d = new Date(now.getTime() + i * 86400000);
    days.push(d.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }));
  }
  return days;
}

function message(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something went wrong. Please try again.";
}

// A recognisable icon for each kind of department; anything else gets the hospital.
const DEPARTMENT_ICONS: [RegExp, LucideIcon][] = [
  [/paediat|pediat|child/i, Baby], [/ortho|bone|spine/i, Bone], [/derma|skin/i, Hand], [/psych|mental|wellness|mind/i, Brain],
  [/cardio|heart/i, HeartPulse], [/eye|ophthal/i, Eye], [/\bent\b|ear|nose/i, Ear], [/general|medicine|physician/i, Stethoscope],
];
const departmentIcon = (name: string): LucideIcon => DEPARTMENT_ICONS.find(([re]) => re.test(name))?.[1] ?? Hospital;

function initials(name: string): string {
  const parts = name.replace(/^Dr\.?\s+/i, "").split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

const istHour = (iso: string) => Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }).format(new Date(iso)));

function dayParts(day: string, lang: Lang) {
  const date = new Date(`${day}T12:00:00+05:30`);
  const locale = lang === "hi" ? "hi-IN" : "en-IN";
  const part = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(locale, { ...o, timeZone: "Asia/Kolkata" }).format(date);
  return { weekday: part({ weekday: "short" }), date: part({ day: "numeric" }), month: part({ month: "short" }) };
}

export default function App() {
  const [lang, setLang] = useState<Lang>(() => (localStorageGet("lang") as Lang) || "en");
  const [view, setView] = useState<View>("book");
  const t = strings[lang];

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorageSet("lang", lang);
  }, [lang]);

  return (
    <div className="site">
      <header className="top">
        <div className="top-inner">
          <div className="brand">
            <span className="mark" aria-hidden="true"><Hospital /></span>
            <span className="brand-text"><strong>{t.hospital}</strong><span>{t.tagline}</span></span>
          </div>
          <nav className="tabs" aria-label="Sections">
            <button className={view === "book" ? "tab active" : "tab"} aria-current={view === "book" ? "page" : undefined}
              onClick={() => setView("book")}><CalendarPlus aria-hidden="true" />{t.book}</button>
            <button className={view === "manage" ? "tab active" : "tab"} aria-current={view === "manage" ? "page" : undefined}
              onClick={() => setView("manage")}><ListChecks aria-hidden="true" />{t.manage}</button>
          </nav>
          <div className="lang" role="group" aria-label="Language">
            <Languages aria-hidden="true" />
            <button aria-pressed={lang === "en"} onClick={() => setLang("en")}>English</button>
            <button aria-pressed={lang === "hi"} onClick={() => setLang("hi")} lang="hi">हिन्दी</button>
          </div>
        </div>
      </header>
      {view === "book" && (
        <section className="hero no-print" aria-label={t.title}>
          <div className="hero-inner">
            <p className="hero-title">{t.heroTitle}</p>
            <p className="hero-text">{t.heroText}</p>
            <ul className="trust">
              <li><ShieldCheck aria-hidden="true" />{t.trustSecure}</li>
              <li><Bell aria-hidden="true" />{t.trustReminders}</li>
              <li><CalendarX2 aria-hidden="true" />{t.trustCancel}</li>
            </ul>
          </div>
        </section>
      )}
      <main className={view === "book" ? "page lifted" : "page"}>
        <div className="card">{view === "book" ? <BookFlow t={t} lang={lang} /> : <Manage t={t} lang={lang} />}</div>
      </main>
      <footer className="foot no-print">
        <div className="foot-inner">
          <p className="emergency"><Siren aria-hidden="true" /><span>{t.emergency}</span></p>
          <p className="foot-note">{t.footerPrivacy}</p>
        </div>
      </footer>
    </div>
  );
}

function BookFlow({ t, lang }: { t: Strings; lang: Lang }) {
  const [step, setStep] = useState<Step>("department");
  const [departments, setDepartments] = useState<Department[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [department, setDepartment] = useState<Department>();
  const [doctor, setDoctor] = useState<Doctor>();
  const [day, setDay] = useState(nextDays(1)[0]);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [slot, setSlot] = useState<Slot>();
  const [token, setToken] = useState<string>();
  const [booked, setBooked] = useState<Appointment>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.departments().then(setDepartments).catch((e) => setError(message(e)));
  }, []);

  useEffect(() => {
    if (!doctor) return;
    setSlots([]);
    api.slots(doctor.id, day).then(setSlots).catch((e) => setError(message(e)));
  }, [doctor, day]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  if (step === "done" && booked) {
    return (
      <section className="done">
        <span className="done-icon" aria-hidden="true"><CircleCheck /></span>
        <h1>{t.bookedTitle}</h1>
        <p className="muted">{t.bookedHelp}</p>
        <dl className="summary">
          <div><dt>{t.stepDoctor}</dt><dd>{booked.doctor_name}</dd></div>
          {/* The department just chosen; My bookings shows its public name, as messages do. */}
          <div><dt>{t.stepDepartment}</dt><dd>{department?.name ?? booked.department_name}</dd></div>
          <div><dt>{t.stepTime}</dt><dd>{formatDay(booked.starts_at, lang)}, {formatTime(booked.starts_at, lang)}</dd></div>
          <div><dt>{t.reference}</dt><dd className="mono">{booked.reference}</dd></div>
        </dl>
        <button className="primary" onClick={() => { setStep("department"); setBooked(undefined); setSlot(undefined); }}>
          {t.bookAnother}
        </button>
      </section>
    );
  }

  const current = STEPS.indexOf(step);
  const labels = [t.stepDepartment, t.stepDoctor, t.stepTime, t.stepPhone, t.stepDetails];
  return (
    <>
      <ol className="steps" aria-label="Progress">
        {labels.map((label, i) => (
          <li key={label} className={i < current ? "past" : i === current ? "now" : ""} aria-current={i === current ? "step" : undefined}>
            <span className="num">{i < current ? <Check aria-hidden="true" /> : i + 1}</span>
            <span className="label">{label}</span>
          </li>
        ))}
      </ol>
      {(step === "phone" || step === "details") && doctor && slot && (
        <div className="selection" aria-label={t.yourAppointment}>
          <span className="selection-avatar" aria-hidden="true">{initials(doctor.full_name)}</span>
          <div>
            <strong>{doctor.full_name}</strong>
            <span>{department?.name}</span>
          </div>
          <div className="selection-when">
            <span><CalendarDays aria-hidden="true" />{formatDay(slot.starts_at, lang)}</span>
            <span><Clock aria-hidden="true" />{formatTime(slot.starts_at, lang)}</span>
          </div>
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}

      {step === "department" && (
        <section>
          <h1>{t.chooseDepartment}</h1>
          <div className="choices">
            {departments.map((d) => {
              const Icon = departmentIcon(d.name);
              return (
                <button key={d.id} className="choice" disabled={busy} onClick={() => run(async () => {
                  setDepartment(d);
                  setDoctors(await api.doctors(d.id));
                  setStep("doctor");
                })}>
                  <span className="choice-icon" aria-hidden="true"><Icon /></span>
                  <span className="choice-text"><strong>{d.name}</strong></span>
                  <ChevronRight className="chev" aria-hidden="true" />
                </button>
              );
            })}
          </div>
        </section>
      )}

      {step === "doctor" && (
        <section>
          <h1>{t.chooseDoctor}</h1>
          <p className="muted">{department?.name}</p>
          <div className="choices">
            {doctors.map((d) => (
              <button key={d.id} className="choice" onClick={() => { setDoctor(d); setStep("time"); }}>
                <span className="choice-avatar" aria-hidden="true">{initials(d.full_name)}</span>
                <span className="choice-text"><strong>{d.full_name}</strong><span>{department?.name}</span></span>
                <ChevronRight className="chev" aria-hidden="true" />
              </button>
            ))}
          </div>
          <button className="link back" onClick={() => setStep("department")}><ChevronLeft aria-hidden="true" />{t.back}</button>
        </section>
      )}

      {step === "time" && (
        <section>
          <h1>{t.chooseTime}</h1>
          <p className="muted with-icon"><UserRound aria-hidden="true" />{doctor?.full_name} · {department?.name}</p>
          <div className="days" role="listbox" aria-label={t.stepTime}>
            {nextDays(14).map((d) => {
              const p = dayParts(d, lang);
              return (
                <button key={d} role="option" aria-selected={d === day} aria-label={formatDay(`${d}T12:00:00+05:30`, lang)}
                  className={d === day ? "day on" : "day"} onClick={() => setDay(d)}>
                  <span className="dow">{p.weekday}</span><span className="dnum">{p.date}</span><span className="mon">{p.month}</span>
                </button>
              );
            })}
          </div>
          {slots.length === 0 ? <p className="empty-note"><CalendarX2 aria-hidden="true" />{t.noSlots}</p> : (
            <div className="slot-groups">
              {([[t.morning, Sun, (h: number) => h < 12], [t.afternoon, Sunset, (h: number) => h >= 12 && h < 17], [t.evening, Moon, (h: number) => h >= 17]] as const)
                .map(([label, Icon, inPart]) => {
                  const group = slots.filter((s) => inPart(istHour(s.starts_at)));
                  if (group.length === 0) return null;
                  return (
                    <div key={label} className="slot-group">
                      <h2 className="slot-head"><Icon aria-hidden="true" />{label}<span>{group.length}</span></h2>
                      <div className="slots">
                        {group.map((s) => (
                          <button key={s.starts_at} className="slot" onClick={() => { setSlot(s); setStep(token ? "details" : "phone"); }}>
                            {formatTime(s.starts_at, lang)}
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
            </div>
          )}
          <button className="link back" onClick={() => setStep("doctor")}><ChevronLeft aria-hidden="true" />{t.back}</button>
        </section>
      )}

      {step === "phone" && (
        <PhoneCheck t={t} lang={lang} purpose="booking" onVerified={(tok) => { setToken(tok); setStep("details"); }} />
      )}

      {step === "details" && doctor && slot && token && (
        <Details
          t={t}
          lang={lang}
          busy={busy}
          summary={`${doctor.full_name} · ${formatDay(slot.starts_at, lang)}, ${formatTime(slot.starts_at, lang)}`}
          onBack={() => setStep("time")}
          onSubmit={(details) => run(async () => {
            const appointment = await api.book(token, {
              doctor_id: doctor.id,
              starts_at: slot.starts_at,
              notice_version: NOTICE_VERSION,
              ...details,
            });
            setBooked(appointment);
            setStep("done");
          })}
        />
      )}
    </>
  );
}

function PhoneCheck({ t, lang, purpose, onVerified }: {
  t: Strings; lang: Lang; purpose: "booking" | "manage"; onVerified: (token: string) => void;
}) {
  const [phone, setPhone] = useState("");
  const [challenge, setChallenge] = useState<string>();
  const [devCode, setDevCode] = useState<string | null>();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const result = await api.requestOtp(phone, lang, purpose);
      setChallenge(result.challenge_id);
      setDevCode(result.dev_code);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  async function verify(e: React.FormEvent) {
    e.preventDefault();
    if (!challenge) return;
    setBusy(true);
    setError(undefined);
    try {
      onVerified((await api.verifyOtp(challenge, code)).token);
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h1>{t.phoneTitle}</h1>
      <p className="muted">{purpose === "manage" ? t.manageHelp : t.phoneHelp}</p>
      {error && <p className="error" role="alert">{error}</p>}
      {!challenge ? (
        <form onSubmit={send} className="form">
          <label htmlFor="phone">{t.phoneLabel}</label>
          <div className="phone">
            <span aria-hidden="true">+91</span>
            <input id="phone" inputMode="tel" autoComplete="tel-national" required value={phone}
              onChange={(e) => setPhone(e.target.value)} placeholder="98765 43210" />
          </div>
          <button className="primary" disabled={busy}>{t.sendCode}</button>
        </form>
      ) : (
        <form onSubmit={verify} className="form">
          <label htmlFor="code">{t.codeLabel}</label>
          <input id="code" className="code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} required
            value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
          {devCode && <p className="dev">{t.devCode}: <span className="mono">{devCode}</span></p>}
          <button className="primary" disabled={busy || code.length !== 6}>{t.verify}</button>
          <button type="button" className="link" onClick={() => { setChallenge(undefined); setCode(""); }}>{t.changeNumber}</button>
        </form>
      )}
    </section>
  );
}

type DetailsBody = {
  patient: { full_name: string; date_of_birth: string; sex: string; preferred_language: Lang };
  booking_for: "self" | "child" | "family";
  consent: { whatsapp: boolean; sms: boolean; voice: boolean; follow_up: boolean };
};

function Details({ t, lang, busy, summary, onBack, onSubmit }: {
  t: Strings; lang: Lang; busy: boolean; summary: string; onBack: () => void; onSubmit: (body: DetailsBody) => void;
}) {
  const [bookingFor, setBookingFor] = useState<DetailsBody["booking_for"]>("self");
  const [name, setName] = useState("");
  const [dob, setDob] = useState("");
  const [sex, setSex] = useState("unknown");
  const [language, setLanguage] = useState<Lang>(lang);
  const [whatsapp, setWhatsapp] = useState(false);
  const [sms, setSms] = useState(false);
  const [voice, setVoice] = useState(false);
  const [followUp, setFollowUp] = useState(false);
  const today = useMemo(() => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }), []);

  return (
    <section>
      <h1>{t.detailsTitle}</h1>
      <p className="muted">{summary}</p>
      <form className="form" onSubmit={(e) => {
        e.preventDefault();
        onSubmit({
          patient: { full_name: name, date_of_birth: dob, sex, preferred_language: language },
          booking_for: bookingFor,
          consent: { whatsapp, sms, voice, follow_up: followUp && (whatsapp || sms) },
        });
      }}>
        <fieldset className="segmented">
          <legend>{t.bookingFor}</legend>
          {(["self", "child", "family"] as const).map((v) => (
            <label key={v} className={bookingFor === v ? "on" : ""}>
              <input type="radio" name="for" value={v} checked={bookingFor === v} onChange={() => setBookingFor(v)} />
              {v === "self" ? t.myself : v === "child" ? t.child : t.family}
            </label>
          ))}
        </fieldset>
        <label htmlFor="name">{t.fullName}</label>
        <input id="name" required minLength={2} maxLength={120} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
        <div className="row">
          <div>
            <label htmlFor="dob">{t.dob}</label>
            <input id="dob" type="date" required max={today} value={dob} onChange={(e) => setDob(e.target.value)} />
          </div>
          <div>
            <label htmlFor="sex">{t.sex}</label>
            <select id="sex" value={sex} onChange={(e) => setSex(e.target.value)}>
              <option value="unknown">{t.preferNot}</option>
              <option value="female">{t.female}</option>
              <option value="male">{t.male}</option>
              <option value="other">{t.other}</option>
            </select>
          </div>
          <div>
            <label htmlFor="msg-lang">{t.language}</label>
            <select id="msg-lang" value={language} onChange={(e) => setLanguage(e.target.value as Lang)}>
              <option value="en">English</option>
              <option value="hi">हिन्दी</option>
            </select>
          </div>
        </div>

        <fieldset className="consent">
          <legend>{t.consentTitle}</legend>
          <p className="muted">{t.consentHelp}</p>
          <label className="check"><input type="checkbox" checked={whatsapp} onChange={(e) => setWhatsapp(e.target.checked)} />{t.consentWhatsApp}</label>
          <label className="check"><input type="checkbox" checked={sms} onChange={(e) => setSms(e.target.checked)} />{t.consentSms}</label>
          <label className="check"><input type="checkbox" checked={voice} onChange={(e) => setVoice(e.target.checked)} />{t.consentVoice}</label>
          {bookingFor === "child" && (whatsapp || sms || voice) && <p className="note">{t.guardianNote}</p>}
        </fieldset>
        <fieldset className="consent">
          <legend>{t.followUpTitle}</legend>
          <p className="muted">{t.followUpHelp}</p>
          <label className="check">
            <input type="checkbox" checked={followUp && (whatsapp || sms)} disabled={!whatsapp && !sms}
              onChange={(e) => setFollowUp(e.target.checked)} />{t.consentFollowUp}
          </label>
          {!whatsapp && !sms && <p className="muted">{t.followUpNeedsChannel}</p>}
        </fieldset>
        <p className="notice">{t.notice}</p>

        <div className="actions">
          <button type="button" className="link" onClick={onBack}>{t.back}</button>
          <button className="primary" disabled={busy}>{t.confirm}</button>
        </div>
      </form>
    </section>
  );
}

function Manage({ t, lang }: { t: Strings; lang: Lang }) {
  const [token, setToken] = useState<string>();
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [consents, setConsents] = useState<ConsentState[]>([]);
  const [confirming, setConfirming] = useState<string>();
  const [error, setError] = useState<string>();

  async function load(tok: string) {
    try {
      const [a, c] = await Promise.all([api.myAppointments(tok), api.consents(tok)]);
      setAppointments(a);
      setConsents(c);
    } catch (e) {
      setError(message(e));
    }
  }

  if (!token) {
    return <PhoneCheck t={t} lang={lang} purpose="manage" onVerified={(tok) => { setToken(tok); load(tok); }} />;
  }

  const isOn = (channel: string, purpose = "appointment_reminders") =>
    consents.some((c) => c.channel === channel && c.purpose === purpose && c.action === "granted");

  return (
    <section>
      <h1>{t.upcoming}</h1>
      {error && <p className="error" role="alert">{error}</p>}
      {appointments.length === 0 ? <p className="muted">{t.none}</p> : (
        <ul className="list">
          {appointments.map((a) => (
            <li key={a.id}>
              <div>
                <strong>{formatDay(a.starts_at, lang)}, {formatTime(a.starts_at, lang)}</strong>
                <span className="muted">{a.patient_first_name} {t.with} {a.doctor_name} · {a.department_name}</span>
              </div>
              {confirming === a.id ? (
                <div className="inline-confirm">
                  <span>{t.cancelConfirm}</span>
                  <button className="danger" onClick={async () => {
                    try { await api.cancel(token, a.id); setConfirming(undefined); await load(token); }
                    catch (e) { setError(message(e)); }
                  }}>{t.yesCancel}</button>
                  <button className="link" onClick={() => setConfirming(undefined)}>{t.keep}</button>
                </div>
              ) : (
                <button className="secondary" onClick={() => setConfirming(a.id)}>{t.cancel}</button>
              )}
            </li>
          ))}
        </ul>
      )}

      <h2>{t.reminderSettings}</h2>
      <ul className="list">
        {(["whatsapp", "sms", "voice"] as const).map((channel) => (
          <li key={channel}>
            <div>
              <strong>{t[channel]}</strong>
              <span className="muted">{isOn(channel) ? t.on : t.off}</span>
            </div>
            <button className="secondary" aria-label={`${isOn(channel) ? t.turnOff : t.turnOn}: ${t[channel]}`} onClick={async () => {
              try { setConsents(await api.changeConsent(token, channel, isOn(channel) ? "withdrawn" : "granted")); }
              catch (e) { setError(message(e)); }
            }}>{isOn(channel) ? t.turnOff : t.turnOn}</button>
          </li>
        ))}
      </ul>
      <h2>{t.followUpTitle}</h2>
      <ul className="list">
        {(["whatsapp", "sms"] as const).map((channel) => (
          <li key={channel}>
            <div>
              <strong>{channel === "whatsapp" ? t.followUpWhatsApp : t.followUpSms}</strong>
              <span className="muted">{isOn(channel, "follow_up_care") ? t.on : t.off}</span>
            </div>
            <button className="secondary"
              aria-label={`${isOn(channel, "follow_up_care") ? t.turnOff : t.turnOn}: ${channel === "whatsapp" ? t.followUpWhatsApp : t.followUpSms}`}
              onClick={async () => {
              const action = isOn(channel, "follow_up_care") ? "withdrawn" : "granted";
              try { setConsents(await api.changeConsent(token, channel, action, "follow_up_care")); }
              catch (e) { setError(message(e)); }
            }}>{isOn(channel, "follow_up_care") ? t.turnOff : t.turnOn}</button>
          </li>
        ))}
      </ul>

      <Privacy t={t} lang={lang} token={token} />
    </section>
  );
}

const KIND_LABEL: Record<DataRequestKind, keyof Strings> = {
  access: "kindAccess", correction: "kindCorrection", erasure: "kindErasure", grievance: "kindGrievance",
};
const STATUS_LABEL: Record<string, keyof Strings> = {
  open: "statusOpen", in_progress: "statusInProgress", done: "statusDone", rejected: "statusRejected",
};

function Privacy({ t, lang, token }: { t: Strings; lang: Lang; token: string }) {
  const [requests, setRequests] = useState<DataRequest[]>([]);
  const [patients, setPatients] = useState<PhonePatient[]>([]);
  const [kind, setKind] = useState<DataRequestKind>("access");
  const [patientId, setPatientId] = useState("");
  const [details, setDetails] = useState("");
  const [sent, setSent] = useState<string>();
  const [error, setError] = useState<string>();
  const [viewing, setViewing] = useState<MyData>();

  useEffect(() => {
    Promise.all([api.dataRequests(token), api.phonePatients(token)])
      .then(([r, p]) => { setRequests(r); setPatients(p); if (p.length === 1) setPatientId(p[0].id); })
      .catch((e) => setError(message(e)));
  }, [token]);

  async function send() {
    setError(undefined);
    setSent(undefined);
    try {
      const created = await api.raiseDataRequest(token, { kind, patient_id: patientId || null, details: details.trim() });
      setRequests([created, ...requests]);
      setSent(created.reference);
      setDetails("");
    } catch (e) {
      setError(message(e));
    }
  }

  if (viewing) return <MyDataView t={t} lang={lang} data={viewing} onClose={() => setViewing(undefined)} />;

  const needsPatient = kind !== "grievance";
  return (
    <>
      <h2>{t.privacyTitle}</h2>
      <p className="muted">{t.privacyHelp}</p>
      {error && <p className="error" role="alert">{error}</p>}
      {requests.length > 0 && (
        <>
          <h3>{t.yourRequests}</h3>
          <ul className="list">
            {requests.map((r) => (
              <li key={r.id}>
                <div>
                  <strong>{t[KIND_LABEL[r.kind]]}{r.patient_name ? ` · ${r.patient_name}` : ""}</strong>
                  <span className="muted">
                    {t.reference} {r.reference} · {t[STATUS_LABEL[r.status] ?? "statusOpen"]}
                    {(r.status === "open" || r.status === "in_progress") && <> · {t.dueBy} {formatDay(r.due_at, lang)}</>}
                  </span>
                  {r.resolution && <p className="resolution">{r.resolution}</p>}
                </div>
                {r.data_available_until && new Date(r.data_available_until) > new Date() && (
                  <div className="request-action">
                    <button className="secondary" onClick={async () => {
                      try { setViewing(await api.myData(token, r.id)); } catch (e) { setError(message(e)); }
                    }}>{t.viewData}</button>
                    <span className="muted">{t.availableUntil} {formatDay(r.data_available_until, lang)}</span>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      <div className="request-form">
        <label>{t.requestKind}
          <select value={kind} onChange={(e) => setKind(e.target.value as DataRequestKind)}>
            {(Object.keys(KIND_LABEL) as DataRequestKind[]).map((k) => <option key={k} value={k}>{t[KIND_LABEL[k]]}</option>)}
          </select>
        </label>
        <label>{t.requestPatient}
          <select value={patientId} onChange={(e) => setPatientId(e.target.value)}>
            {(!needsPatient || patients.length !== 1) && <option value="">{needsPatient ? "—" : t.notOnePatient}</option>}
            {patients.map((p) => <option key={p.id} value={p.id}>{p.full_name}</option>)}
          </select>
          {needsPatient && patients.length === 0 && <span className="hint">{t.noPatients}</span>}
        </label>
        <label>{t.requestDetails}
          <textarea rows={4} maxLength={2000} value={details} onChange={(e) => setDetails(e.target.value)} />
          <span className="hint">{t.requestDetailsHelp}</span>
        </label>
        <button className="primary" disabled={details.trim().length < 5 || (needsPatient && !patientId)} onClick={send}>
          {t.sendRequest}
        </button>
        {sent && <p className="success" role="status">{t.requestSent} · {t.reference} {sent}</p>}
      </div>
    </>
  );
}

function MyDataView({ t, lang, data, onClose }: { t: Strings; lang: Lang; data: MyData; onClose: () => void }) {
  const when = (iso: string) => `${formatDay(iso, lang)}, ${formatTime(iso, lang)}`;
  const words = (s: string | null) => (s ?? "").replace(/_/g, " ");
  const none = <p className="muted">{t.dataNone}</p>;
  return (
    <section className="my-data">
      <div className="row-actions no-print">
        <button className="secondary" onClick={() => window.print()}>{t.printData}</button>
        <button className="link" onClick={onClose}>{t.closeData}</button>
      </div>
      <h2>{data.hospital}</h2>
      <p className="muted">{t.dataPrepared} {when(data.generated_at)}</p>

      <h3>{t.dataPatient}</h3>
      <dl className="facts">
        <dt>{t.dataName}</dt><dd>{data.patient.full_name}</dd>
        <dt>{t.dataNumber}</dt><dd>{data.patient.mrn}</dd>
        <dt>{t.dataDob}</dt><dd>{data.patient.date_of_birth
          ? new Date(`${data.patient.date_of_birth}T00:00:00`).toLocaleDateString(lang === "hi" ? "hi-IN" : "en-IN", { day: "numeric", month: "long", year: "numeric" })
          : "—"}</dd>
      </dl>

      <h3>{t.dataPhones}</h3>
      {data.phones.length ? <ul className="plain">{data.phones.map((p) => <li key={p}>{p}</li>)}</ul> : none}

      <h3>{t.dataAppointments}</h3>
      {data.appointments.length ? (
        <ul className="plain">{data.appointments.map((a) => (
          <li key={a.starts_at + a.doctor}>{when(a.starts_at)} · {a.doctor}, {a.department} · {words(a.status)}</li>
        ))}</ul>
      ) : none}

      <h3>{t.dataConsents}</h3>
      {data.consent_history.length ? (
        <ul className="plain">{data.consent_history.map((c, i) => (
          <li key={i}>{when(c.at)} · {c.phone} · {words(c.channel)}, {words(c.purpose)}: {words(c.action)} ({words(c.source)})</li>
        ))}</ul>
      ) : none}

      <h3>{t.dataMessages}</h3>
      {data.messages.length ? (
        <ul className="plain">{data.messages.map((m, i) => (
          <li key={i}>{when(m.at)} · {words(m.direction)} {words(m.channel)} · {m.text ?? words(m.about)} ({words(m.status)})</li>
        ))}</ul>
      ) : none}

      <h3>{t.dataCalls}</h3>
      {data.calls.length ? (
        <ul className="plain">{data.calls.map((c, i) => (
          <li key={i}>{when(c.at)} · {words(c.direction)} · {c.duration_seconds ?? 0}s{c.recorded ? ` · ${t.dataRecorded}` : ""}</li>
        ))}</ul>
      ) : none}
    </section>
  );
}

function localStorageGet(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function localStorageSet(key: string, value: string) {
  try { window.localStorage.setItem(key, value); } catch { /* storage unavailable */ }
}
