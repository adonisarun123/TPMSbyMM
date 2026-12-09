import { useEffect, useState } from "react";
import { CalendarCheck, ChevronRight, Hospital, KeyRound, MessageSquareText, PhoneCall, ShieldCheck, TriangleExclamationPoint } from "lucide-react";
import { api, errorText, StaffMember } from "../api";
import { AUTH_MODE, rememberDevStaff, setToken, startCognitoLogin } from "../auth";
import { initials } from "../people";

export default function Login({ error }: { error?: string }) {
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [problem, setProblem] = useState(error);

  useEffect(() => {
    if (AUTH_MODE === "dev") api.devStaff().then(setStaff).catch((e) => setProblem(errorText(e)));
  }, []);

  return (
    <div className="login">
      <aside className="login-aside">
        <div className="brand">
          <span className="mark" aria-hidden="true"><Hospital /></span>
          <span className="brand-text"><strong>Hospital PMS</strong><span>Patient Management System</span></span>
        </div>
        <div>
          <h2>Every patient conversation, in one place.</h2>
          <p>Appointments, calls, WhatsApp and SMS reminders, and patient records, for the hospital's front office and care teams.</p>
          <ul className="features">
            <li><CalendarCheck aria-hidden="true" /><span>Appointments and reminders that patients confirm with one tap</span></li>
            <li><PhoneCall aria-hidden="true" /><span>Incoming calls matched to the patient before you say hello</span></li>
            <li><MessageSquareText aria-hidden="true" /><span>WhatsApp and SMS from approved templates only</span></li>
            <li><ShieldCheck aria-hidden="true" /><span>Every view of patient data recorded in a tamper-evident audit log</span></li>
          </ul>
        </div>
        <small>For authorised hospital staff only. Activity is logged.</small>
      </aside>
      <main className="login-main">
        <div className="login-card">
          <div>
            <h1>Sign in</h1>
          </div>
          <p className="muted">Use your hospital account. You will be asked for your authenticator code.</p>
          {problem && <p className="error" role="alert"><TriangleExclamationPoint aria-hidden="true" size={18} />{problem}</p>}
          {AUTH_MODE === "cognito" ? (
            <button className="primary wide" onClick={() => startCognitoLogin()}><KeyRound aria-hidden="true" />Sign in with your hospital account</button>
          ) : (
            <>
              <p className="dev-note"><TriangleExclamationPoint aria-hidden="true" size={16} />Development sign-in: choose a sample staff member.</p>
              <ul className="pick">
                {staff.map((s) => (
                  <li key={s.id}>
                    <button onClick={async () => {
                      try { rememberDevStaff(s.id); setToken((await api.devLogin(s.id)).access_token); }
                      catch (e) { setProblem(errorText(e)); }
                    }}>
                      <span className="avatar" aria-hidden="true">{initials(s.full_name)}</span>
                      <span className="who-text"><strong>{s.full_name}</strong></span>
                      <span className="role">{s.role.replace("_", " ").toLowerCase()}</span>
                      <ChevronRight aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </main>
    </div>
  );
}
