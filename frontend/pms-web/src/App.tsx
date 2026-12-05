import { useCallback, useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, errorText, Me, Role } from "./api";
import { AUTH_MODE, finishCognitoLogin, onTokenChange, getToken, setToken, signOut } from "./auth";
import Login from "./pages/Login";
import Appointments from "./pages/Appointments";
import Patients from "./pages/Patients";
import PatientDetail from "./pages/PatientDetail";
import CallList from "./pages/CallList";
import Inbox from "./pages/Inbox";
import Audit from "./pages/Audit";
import Staff from "./pages/Staff";
import Setup from "./pages/Setup";
import Presence from "./pages/Presence";
import Reviews from "./pages/Reviews";
import DataRequests from "./pages/DataRequests";
import Reports from "./pages/Reports";
import Templates from "./pages/Templates";
import AgentConsole from "./AgentConsole";

// Mirrors backend/src/mmpms/roles.py. The server enforces these; the menu only hides what can't be used.
const VIEW_PATIENTS: Role[] = ["SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR"];
const CALL_LIST: Role[] = ["SUPERVISOR", "AGENT", "FRONT_DESK"];
const INBOX: Role[] = ["SUPERVISOR", "AGENT"];
const TAKE_CALLS: Role[] = ["SUPERVISOR", "AGENT"];
const CLICK_TO_CALL: Role[] = ["SUPERVISOR", "AGENT", "FRONT_DESK"];
const PLAY_RECORDINGS: Role[] = ["SUPERVISOR", "AGENT"];
const RECORD_OUTCOME: Role[] = ["SUPERVISOR", "FRONT_DESK", "AGENT", "DOCTOR"];
const CORRECT_PATIENTS: Role[] = ["SUPERVISOR", "AGENT", "FRONT_DESK"]; // also logs data requests
const SEND_DELAY_NOTICES: Role[] = ["SUPERVISOR", "FRONT_DESK"];
const TEMPLATES: Role[] = ["ADMIN", "AUDITOR"]; // admin drafts, auditor approves

const NAV: { to: string; label: string; roles: Role[] }[] = [
  { to: "/appointments", label: "Appointments", roles: VIEW_PATIENTS },
  { to: "/patients", label: "Patients", roles: VIEW_PATIENTS },
  { to: "/calls", label: "Call list", roles: CALL_LIST },
  { to: "/inbox", label: "WhatsApp inbox", roles: INBOX },
  { to: "/agents", label: "Agents", roles: ["SUPERVISOR"] },
  { to: "/reports", label: "Reports", roles: ["SUPERVISOR", "ADMIN"] },
  { to: "/audit", label: "Audit log", roles: ["AUDITOR"] },
  { to: "/reviews", label: "Break-glass reviews", roles: ["AUDITOR"] },
  { to: "/data-requests", label: "Data requests", roles: ["AUDITOR"] },
  { to: "/templates", label: "Message templates", roles: TEMPLATES },
  { to: "/staff", label: "Staff", roles: ["ADMIN"] },
  { to: "/setup", label: "Departments and doctors", roles: ["ADMIN"] },
];

const ROLE_NAMES: Record<Role, string> = {
  ADMIN: "Admin", SUPERVISOR: "Supervisor", AGENT: "Agent", FRONT_DESK: "Front desk", DOCTOR: "Doctor", AUDITOR: "Auditor",
};

// Shared front-desk computers lock after this long without use. Admins and auditors get less.
const IDLE_MINUTES: Record<Role, number> = {
  ADMIN: 10, AUDITOR: 10, SUPERVISOR: 15, AGENT: 15, FRONT_DESK: 15, DOCTOR: 15,
};

function useIdleSignOut(me: Me | null, onIdle: (minutes: number) => void) {
  useEffect(() => {
    if (!me) return;
    const minutes = IDLE_MINUTES[me.role];
    let timer = window.setTimeout(() => onIdle(minutes), minutes * 60000);
    const reset = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => onIdle(minutes), minutes * 60000);
    };
    const events = ["mousemove", "keydown", "click", "touchstart", "scroll"];
    events.forEach((e) => window.addEventListener(e, reset, { passive: true }));
    return () => {
      window.clearTimeout(timer);
      events.forEach((e) => window.removeEventListener(e, reset));
    };
  }, [me, onIdle]);
}

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string>();
  useIdleSignOut(me, useCallback((minutes: number) => {
    setError(`You were signed out after ${minutes} minutes without activity.`);
    setToken(null);
  }, []));
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => onTokenChange(() => {
    if (!getToken()) setMe(null);
    else api.me().then((m) => { setError(undefined); setMe(m); }).catch((e) => setError(errorText(e)));
  }), []);

  useEffect(() => {
    if (location.pathname === "/auth/callback" && AUTH_MODE === "cognito") {
      finishCognitoLogin(location.search).then(() => navigate("/", { replace: true })).catch((e) => setError(errorText(e)));
    }
  }, [location.pathname, location.search, navigate]);

  if (!me) return <Login error={error} />;

  const allowed = NAV.filter((item) => item.roles.includes(me.role));
  const home = allowed[0]?.to ?? "/appointments";
  const can = (roles: Role[]) => roles.includes(me.role);

  return (
    <div className="shell">
      <aside className="side">
        <div className="brand"><span className="mark" aria-hidden="true">+</span>PMS</div>
        <nav aria-label="Main">
          {allowed.map((item) => (
            <NavLink key={item.to} to={item.to} className={({ isActive }) => (isActive ? "nav on" : "nav")}>{item.label}</NavLink>
          ))}
        </nav>
        {can(TAKE_CALLS) && <AgentConsole />}
        <div className="who">
          <strong>{me.full_name}</strong>
          <span>{ROLE_NAMES[me.role]}</span>
          <button className="link" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <main className="content">
        <Routes>
          <Route path="/" element={<Navigate to={home} replace />} />
          <Route path="/auth/callback" element={<Navigate to={home} replace />} />
          {can(VIEW_PATIENTS) && <Route path="/appointments" element={<Appointments canManage={can(CALL_LIST)} canRecord={can(RECORD_OUTCOME)} canDelay={can(SEND_DELAY_NOTICES)} />} />}
          {can(VIEW_PATIENTS) && <Route path="/patients" element={<Patients canCreate={can(CALL_LIST)} />} />}
          {can(VIEW_PATIENTS) && <Route path="/patients/:id" element={<PatientDetail canManage={can(CALL_LIST)} canCall={can(CLICK_TO_CALL)} canPlay={can(PLAY_RECORDINGS)} canMerge={me.role === "SUPERVISOR"} canCorrect={can(CORRECT_PATIENTS)} />} />}
          {can(CALL_LIST) && <Route path="/calls" element={<CallList />} />}
          {can(INBOX) && <Route path="/inbox" element={<Inbox />} />}
          {can(["AUDITOR"]) && <Route path="/audit" element={<Audit />} />}
          {can(["AUDITOR"]) && <Route path="/reviews" element={<Reviews />} />}
          {can(["AUDITOR"]) && <Route path="/data-requests" element={<DataRequests />} />}
          {can(TEMPLATES) && <Route path="/templates" element={<Templates role={me.role} />} />}
          {can(["SUPERVISOR"]) && <Route path="/agents" element={<Presence />} />}
          {can(["SUPERVISOR", "ADMIN"]) && <Route path="/reports" element={<Reports />} />}
          {can(["ADMIN"]) && <Route path="/staff" element={<Staff selfId={me.id} />} />}
          {can(["ADMIN"]) && <Route path="/setup" element={<Setup />} />}
          <Route path="*" element={<Navigate to={home} replace />} />
        </Routes>
      </main>
    </div>
  );
}
