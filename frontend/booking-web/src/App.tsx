import { useEffect, useMemo, useState } from "react";
import { api, ApiError, Appointment, ConsentState, Department, Doctor, Slot } from "./api";
import { formatDay, formatTime, Lang, strings, Strings } from "./i18n";

const NOTICE_VERSION = "2026-12-v1";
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

export default function App() {
  const [lang, setLang] = useState<Lang>(() => (localStorageGet("lang") as Lang) || "en");
  const [view, setView] = useState<View>("book");
  const t = strings[lang];

  useEffect(() => {
    document.documentElement.lang = lang;
    localStorageSet("lang", lang);
  }, [lang]);

  return (
    <div className="page">
      <header className="top">
        <div className="brand">
          <span className="mark" aria-hidden="true">+</span>
          <span>{t.hospital}</span>
        </div>
        <nav className="tabs" aria-label="Sections">
          <button className={view === "book" ? "tab active" : "tab"} onClick={() => setView("book")}>{t.book}</button>
          <button className={view === "manage" ? "tab active" : "tab"} onClick={() => setView("manage")}>{t.manage}</button>
        </nav>
        <div className="lang" role="group" aria-label="Language">
          <button aria-pressed={lang === "en"} onClick={() => setLang("en")}>English</button>
          <button aria-pressed={lang === "hi"} onClick={() => setLang("hi")} lang="hi">हिन्दी</button>
        </div>
      </header>
      <main className="card">{view === "book" ? <BookFlow t={t} lang={lang} /> : <Manage t={t} lang={lang} />}</main>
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
        <h1>{t.bookedTitle}</h1>
        <dl className="summary">
          <div><dt>{t.stepDoctor}</dt><dd>{booked.doctor_name}</dd></div>
          <div><dt>{t.stepDepartment}</dt><dd>{booked.department_name}</dd></div>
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
            <span className="num">{i + 1}</span>
            <span className="label">{label}</span>
          </li>
        ))}
      </ol>
      {error && <p className="error" role="alert">{error}</p>}

      {step === "department" && (
        <section>
          <h1>{t.chooseDepartment}</h1>
          <div className="choices">
            {departments.map((d) => (
              <button key={d.id} className="choice" onClick={() => run(async () => {
                setDepartment(d);
                setDoctors(await api.doctors(d.id));
                setStep("doctor");
              })}>{d.name}</button>
            ))}
          </div>
        </section>
      )}

      {step === "doctor" && (
        <section>
          <h1>{t.chooseDoctor}</h1>
          <p className="muted">{department?.name}</p>
          <div className="choices">
            {doctors.map((d) => (
              <button key={d.id} className="choice" onClick={() => { setDoctor(d); setStep("time"); }}>{d.full_name}</button>
            ))}
          </div>
          <button className="link" onClick={() => setStep("department")}>{t.back}</button>
        </section>
      )}

      {step === "time" && (
        <section>
          <h1>{t.chooseTime}</h1>
          <p className="muted">{doctor?.full_name}</p>
          <div className="days" role="listbox" aria-label={t.stepTime}>
            {nextDays(14).map((d) => (
              <button key={d} role="option" aria-selected={d === day} className={d === day ? "day on" : "day"} onClick={() => setDay(d)}>
                {formatDay(`${d}T12:00:00+05:30`, lang)}
              </button>
            ))}
          </div>
          {slots.length === 0 ? <p className="muted">{t.noSlots}</p> : (
            <div className="slots">
              {slots.map((s) => (
                <button key={s.starts_at} className="slot" onClick={() => { setSlot(s); setStep(token ? "details" : "phone"); }}>
                  {formatTime(s.starts_at, lang)}
                </button>
              ))}
            </div>
          )}
          <button className="link" onClick={() => setStep("doctor")}>{t.back}</button>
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
      <p className="muted">{t.phoneHelp}</p>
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
  consent: { whatsapp: boolean; sms: boolean; voice: boolean };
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
          consent: { whatsapp, sms, voice },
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

  const isOn = (channel: string) =>
    consents.some((c) => c.channel === channel && c.purpose === "appointment_reminders" && c.action === "granted");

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
            <button className="secondary" onClick={async () => {
              try { setConsents(await api.changeConsent(token, channel, isOn(channel) ? "withdrawn" : "granted")); }
              catch (e) { setError(message(e)); }
            }}>{isOn(channel) ? t.turnOff : t.turnOn}</button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function localStorageGet(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
function localStorageSet(key: string, value: string) {
  try { window.localStorage.setItem(key, value); } catch { /* storage unavailable */ }
}
