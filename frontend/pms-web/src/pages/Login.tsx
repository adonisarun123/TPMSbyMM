import { useEffect, useState } from "react";
import { api, errorText, StaffMember } from "../api";
import { AUTH_MODE, rememberDevStaff, setToken, startCognitoLogin } from "../auth";

export default function Login({ error }: { error?: string }) {
  const [staff, setStaff] = useState<StaffMember[]>([]);
  const [problem, setProblem] = useState(error);

  useEffect(() => {
    if (AUTH_MODE === "dev") api.devStaff().then(setStaff).catch((e) => setProblem(errorText(e)));
  }, []);

  return (
    <div className="login">
      <div className="login-card">
        <div className="brand"><span className="mark" aria-hidden="true">+</span>PMS</div>
        <h1>Sign in</h1>
        <p className="muted">Patient Management System for hospital staff.</p>
        {problem && <p className="error" role="alert">{problem}</p>}
        {AUTH_MODE === "cognito" ? (
          <button className="primary wide" onClick={() => startCognitoLogin()}>Sign in with your hospital account</button>
        ) : (
          <>
            <p className="dev-note">Development sign-in: choose a seeded staff member.</p>
            <ul className="pick">
              {staff.map((s) => (
                <li key={s.id}>
                  <button onClick={async () => {
                    try { rememberDevStaff(s.id); setToken((await api.devLogin(s.id)).access_token); }
                    catch (e) { setProblem(errorText(e)); }
                  }}>
                    <strong>{s.full_name}</strong><span>{s.role.replace("_", " ").toLowerCase()}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
