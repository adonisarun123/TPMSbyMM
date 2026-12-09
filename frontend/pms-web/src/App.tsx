import { useCallback, useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import {
  Building, CalendarDays, ChartColumn, FileLock, Headset, Hospital, LogOut, Menu, MessageSquareText, PhoneCall,
  ScrollText, ShieldExclamationPoint, UserCog, Users, type LucideIcon, Mail, Calendar,
} from "lucide-react";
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
import { initials } from "./people";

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

type NavItem = { to: string; label: string; roles: Role[]; icon: LucideIcon; section: string };
const NAV: NavItem[] = [
  { to: "/appointments", label: "Appointments", roles: VIEW_PATIENTS, icon: CalendarDays, section: "Front office" },
  { to: "/patients", label: "Patients", roles: VIEW_PATIENTS, icon: Users, section: "Front office" },
  { to: "/calls", label: "Call list", roles: CALL_LIST, icon: PhoneCall, section: "Front office" },
  { to: "/inbox", label: "WhatsApp inbox", roles: INBOX, icon: MessageSquareText, section: "Front office" },
  { to: "/agents", label: "Agents", roles: ["SUPERVISOR"], icon: Headset, section: "Supervision" },
  { to: "/reports", label: "Reports", roles: ["SUPERVISOR", "ADMIN"], icon: ChartColumn, section: "Supervision" },
  { to: "/audit", label: "Audit log", roles: ["AUDITOR"], icon: ScrollText, section: "Compliance" },
  { to: "/reviews", label: "Break-glass reviews", roles: ["AUDITOR"], icon: ShieldExclamationPoint, section: "Compliance" },
  { to: "/data-requests", label: "Data requests", roles: ["AUDITOR"], icon: FileLock, section: "Compliance" },
  { to: "/templates", label: "Message templates", roles: TEMPLATES, icon: Mail, section: "Administration" },
  { to: "/staff", label: "Staff", roles: ["ADMIN"], icon: UserCog, section: "Administration" },
  { to: "/setup", label: "Departments and doctors", roles: ["ADMIN"], icon: Building, section: "Administration" },
];

const TODAY_LABEL = new Intl.DateTimeFormat("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "Asia/Kolkata" });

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
  const [menuOpen, setMenuOpen] = useState(false);
  useEffect(() => setMenuOpen(false), [location.pathname]);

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
  const sections = [...new Set(allowed.map((item) => item.section))];
  const current = allowed.find((item) => location.pathname.startsWith(item.to));

  return (
    <div className={menuOpen ? "shell open" : "shell"}>
      <a className="skip" href="#main">Skip to content</a>
      <aside className="side" aria-label="Sidebar">
        <div className="brand">
          <span className="mark" aria-hidden="true"><Hospital /></span>
          <span className="brand-text"><strong>Hospital PMS</strong><span>Patient Management System</span></span>
        </div>
        <nav aria-label="Main">
          {sections.map((section) => (
            <div key={section}>
              <div className="nav-section">{section}</div>
              {allowed.filter((item) => item.section === section).map(({ to, label, icon: Icon }) => (
                <NavLink key={to} to={to} className={({ isActive }) => (isActive ? "nav on" : "nav")}>
                  <Icon aria-hidden="true" />{label}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
        <div className="side-foot">
          {can(TAKE_CALLS) && <AgentConsole />}
          <div className="who">
            <span className="avatar" aria-hidden="true">{initials(me.full_name)}</span>
            <span className="who-text"><strong>{me.full_name}</strong><span>{ROLE_NAMES[me.role]}</span></span>
            <button className="icon-btn" onClick={signOut} aria-label="Sign out" title="Sign out"><LogOut aria-hidden="true" /></button>
          </div>
        </div>
      </aside>
      <div className="scrim" onClick={() => setMenuOpen(false)} aria-hidden="true" />
      <div className="main">
        <header className="topbar">
          <button className="icon-btn menu-btn" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Menu aria-hidden="true" /></button>
          <div className="crumb">{current ? <><span className="crumb-section">{current.section}</span><span className="crumb-section" aria-hidden="true">/</span><strong>{current.label}</strong></> : <strong>Patient</strong>}</div>
          <div className="spacer" />
          {AUTH_MODE === "dev" && <span className="env" title="Development: test data and mock providers">Development</span>}
          <div className="today"><Calendar aria-hidden="true" /><span>{TODAY_LABEL.format(new Date())}</span></div>
        </header>
      <main className="content" id="main">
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
    </div>
  );
}
