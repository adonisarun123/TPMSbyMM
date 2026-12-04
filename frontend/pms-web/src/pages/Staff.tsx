import { useCallback, useEffect, useState } from "react";
import { api, dateTimeOf, DepartmentAdmin, errorText, Role, StaffDetail } from "../api";

const ROLES: Role[] = ["AGENT", "SUPERVISOR", "FRONT_DESK", "DOCTOR", "AUDITOR", "ADMIN"];
const ROLE_NAMES: Record<Role, string> = {
  ADMIN: "Admin", SUPERVISOR: "Supervisor", AGENT: "Agent", FRONT_DESK: "Front desk", DOCTOR: "Doctor", AUDITOR: "Auditor",
};

export default function Staff({ selfId }: { selfId: string }) {
  const [rows, setRows] = useState<StaffDetail[]>([]);
  const [departments, setDepartments] = useState<DepartmentAdmin[]>([]);
  const [editing, setEditing] = useState<StaffDetail | "new" | null>(null);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();

  const load = useCallback(() => {
    Promise.all([api.adminStaff(), api.adminDepartments()])
      .then(([s, d]) => { setRows(s); setDepartments(d); })
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, done: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Staff</h1>
        <button className="primary" onClick={() => setEditing("new")}>Add staff member</button>
      </header>
      <p className="muted">New staff get an email from AWS Cognito with a temporary password; on first sign-in they set their own password and an authenticator app. Disabling someone blocks them at once.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="ok" role="status">{notice}</p>}
      {editing && (
        <StaffForm member={editing === "new" ? null : editing} departments={departments} onClose={() => setEditing(null)}
          onSaved={(text) => { setEditing(null); setNotice(text); load(); }} />
      )}
      <table className="table">
        <thead><tr><th>Name</th><th>Role</th><th>Phone</th><th>Last sign-in</th><th>Status</th><th /></tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.id}>
              <td>{s.full_name}<span className="sub mono">{s.email}</span></td>
              <td>{ROLE_NAMES[s.role]}</td>
              <td className="mono">{s.phone_masked ?? "—"}</td>
              <td className="muted">{s.last_sign_in ? dateTimeOf(s.last_sign_in) : "never"}</td>
              <td><span className={s.is_active ? "chip confirmed" : "chip cancelled"}>{s.is_active ? "active" : "disabled"}</span></td>
              <td className="actions">
                <button className="small" onClick={() => setEditing(s)}>Edit</button>
                {s.id !== selfId && (s.is_active ? (
                  <button className="small danger-outline" onClick={() => act(() => api.setStaffActive(s.id, false), `${s.full_name} is disabled and signed out.`)}>Disable</button>
                ) : (
                  <button className="small" onClick={() => act(() => api.setStaffActive(s.id, true), `${s.full_name} can sign in again.`)}>Enable</button>
                ))}
                <button className="small" onClick={() => act(() => api.resetMfa(s.id), `${s.full_name} will set up their authenticator app at next sign-in.`)}>Reset authenticator</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function StaffForm({ member, departments, onClose, onSaved }: {
  member: StaffDetail | null; departments: DepartmentAdmin[]; onClose: () => void; onSaved: (text: string) => void;
}) {
  const [form, setForm] = useState({
    email: member?.email ?? "", full_name: member?.full_name ?? "", role: member?.role ?? "AGENT", phone: "",
    department_id: member?.department_id ?? "", telephony_agent_id: member?.telephony_agent_id ?? "",
  });
  const [error, setError] = useState<string>();
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [key]: e.target.value });
  const takesCalls = form.role === "AGENT" || form.role === "SUPERVISOR";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(undefined);
    const common = {
      full_name: form.full_name, role: form.role, phone: form.phone || undefined,
      department_id: form.department_id || undefined,
    };
    try {
      if (member) {
        await api.updateStaff(member.id, { ...common, telephony_agent_id: takesCalls ? form.telephony_agent_id : undefined });
        onSaved(`${form.full_name} updated.`);
      } else {
        await api.createStaff({ ...common, email: form.email });
        onSaved(`${form.full_name} added. They'll get an email to sign in.`);
      }
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div className="panel">
      <h2>{member ? `Edit ${member.full_name}` : "Add staff member"}</h2>
      {error && <p className="error" role="alert">{error}</p>}
      <form className="grid-form" onSubmit={save}>
        <label>Email<input type="email" required disabled={!!member} value={form.email} onChange={set("email")} /></label>
        <label>Full name<input required minLength={2} value={form.full_name} onChange={set("full_name")} /></label>
        <label>Role
          <select value={form.role} onChange={set("role")}>
            {ROLES.map((r) => <option key={r} value={r}>{ROLE_NAMES[r]}</option>)}
          </select>
        </label>
        <label>{member ? "New desk or mobile number" : "Desk or mobile number"}
          <input inputMode="tel" placeholder={member?.phone_masked ?? "Rung first for click-to-call"} value={form.phone} onChange={set("phone")} />
        </label>
        {form.role === "DOCTOR" && (
          <label>Department
            <select value={form.department_id} onChange={set("department_id")}>
              <option value="">None</option>
              {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </label>
        )}
        {member && takesCalls && (
          <label>Exotel agent ID<input value={form.telephony_agent_id} onChange={set("telephony_agent_id")} /></label>
        )}
        <div className="row-actions">
          <button className="primary">Save</button>
          <button type="button" className="link" onClick={onClose}>Close</button>
        </div>
      </form>
    </div>
  );
}
