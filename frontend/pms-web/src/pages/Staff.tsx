import { useCallback, useEffect, useState } from "react";
import { KeyRound, Pencil, Search, UserCheck, UserPlus, UserRoundX, Users, X } from "lucide-react";
import { api, dateTimeOf, DepartmentAdmin, errorText, Role, StaffDetail } from "../api";
import { initials } from "../people";
import { Alert, Empty, PageHead, Stats } from "../ui";

const ROLES: Role[] = ["AGENT", "SUPERVISOR", "FRONT_DESK", "DOCTOR", "AUDITOR", "ADMIN"];
const ROLE_NAMES: Record<Role, string> = {
  ADMIN: "Admin", SUPERVISOR: "Supervisor", AGENT: "Agent", FRONT_DESK: "Front desk", DOCTOR: "Doctor", AUDITOR: "Auditor",
};

export default function Staff({ selfId }: { selfId: string }) {
  const [rows, setRows] = useState<StaffDetail[]>();
  const [departments, setDepartments] = useState<DepartmentAdmin[]>([]);
  const [editing, setEditing] = useState<StaffDetail | "new" | null>(null);
  const [query, setQuery] = useState("");
  const [role, setRole] = useState<Role | "">("");
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();

  const load = useCallback(() => {
    Promise.all([api.adminStaff(), api.adminDepartments()])
      .then(([s, d]) => { setRows(s); setDepartments(d); })
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function act(id: string, action: () => Promise<unknown>, done: string) {
    setError(undefined);
    setNotice(undefined);
    setBusy(id);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(undefined); }
  }

  const all = rows ?? [];
  const q = query.trim().toLowerCase();
  const list = all.filter((s) => (!role || s.role === role) && (!q || s.full_name.toLowerCase().includes(q) || s.email.toLowerCase().includes(q)));
  return (
    <section>
      <PageHead title="Staff"
        description="New staff get an email from AWS Cognito with a temporary password; on first sign-in they set their own password and an authenticator app. Disabling someone signs them out at once.">
        <button className="primary" onClick={() => setEditing("new")}><UserPlus aria-hidden="true" />Add staff member</button>
      </PageHead>
      <Stats label="Staff at a glance" items={[
        { label: "Staff", value: all.length },
        { label: "Active", value: all.filter((s) => s.is_active).length, tone: "ok" },
        { label: "Disabled", value: all.filter((s) => !s.is_active).length, tone: "danger" },
        { label: "Never signed in", value: all.filter((s) => s.is_active && !s.last_sign_in).length, tone: "warn" },
      ]} />
      {error && <Alert>{error}</Alert>}
      {notice && <Alert tone="ok">{notice}</Alert>}
      {editing && (
        <StaffForm key={editing === "new" ? "new" : editing.id} member={editing === "new" ? null : editing} departments={departments}
          onClose={() => setEditing(null)} onSaved={(text) => { setEditing(null); setNotice(text); load(); }}
          onResetMfa={editing === "new" ? undefined : () => act(editing.id, () => api.resetMfa(editing.id),
            `${editing.full_name} will set up their authenticator app at next sign-in.`)} />
      )}
      <div className="toolbar">
        <div className="search-field">
          <Search aria-hidden="true" />
          <input type="search" aria-label="Search staff by name or email" placeholder="Search by name or email" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <select aria-label="Role" value={role} onChange={(e) => setRole(e.target.value as Role | "")}>
          <option value="">All roles</option>
          {ROLES.map((r) => <option key={r} value={r}>{ROLE_NAMES[r]}</option>)}
        </select>
      </div>
      {rows && list.length === 0 ? (
        <Empty icon={Users} title={all.length ? "No staff match" : "No staff yet"}>{all.length ? "Try another name or role." : undefined}</Empty>
      ) : list.length > 0 && (
        <table className="table">
          <thead><tr><th>Name</th><th>Role</th><th>Phone</th><th>Last sign-in</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.id}>
                <td>
                  <span className="person">
                    <span className="avatar sm" aria-hidden="true">{initials(s.full_name)}</span>
                    <span><strong>{s.full_name}</strong>{s.id === selfId && <span className="you">You</span>}<span className="sub">{s.email}</span></span>
                  </span>
                </td>
                <td><span className="badge brand">{ROLE_NAMES[s.role]}</span></td>
                <td className="mono">{s.phone_masked ?? "—"}</td>
                <td className="muted nowrap">{s.last_sign_in ? dateTimeOf(s.last_sign_in) : "Never"}</td>
                <td><span className={s.is_active ? "chip confirmed" : "chip cancelled"}>{s.is_active ? "active" : "disabled"}</span></td>
                <td className="actions nowrap">
                  <button className="small" onClick={() => setEditing(s)} aria-label={`Edit ${s.full_name}`}><Pencil aria-hidden="true" />Edit</button>
                  {s.id !== selfId && (s.is_active ? (
                    <button className="small danger-outline" disabled={busy === s.id}
                      onClick={() => act(s.id, () => api.setStaffActive(s.id, false), `${s.full_name} is disabled and signed out.`)}>
                      <UserRoundX aria-hidden="true" />Disable</button>
                  ) : (
                    <button className="small" disabled={busy === s.id}
                      onClick={() => act(s.id, () => api.setStaffActive(s.id, true), `${s.full_name} can sign in again.`)}>
                      <UserCheck aria-hidden="true" />Enable</button>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function StaffForm({ member, departments, onClose, onSaved, onResetMfa }: {
  member: StaffDetail | null; departments: DepartmentAdmin[]; onClose: () => void; onSaved: (text: string) => void;
  onResetMfa?: () => void;
}) {
  const [form, setForm] = useState({
    email: member?.email ?? "", full_name: member?.full_name ?? "", role: member?.role ?? "AGENT", phone: "",
    department_id: member?.department_id ?? "", telephony_agent_id: member?.telephony_agent_id ?? "",
  });
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [key]: e.target.value });
  const takesCalls = form.role === "AGENT" || form.role === "SUPERVISOR";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(undefined);
    setSaving(true);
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
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>{member ? `Edit ${member.full_name}` : "Add staff member"}</h2>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X aria-hidden="true" /></button>
      </div>
      {error && <Alert>{error}</Alert>}
      <form className="grid-form" onSubmit={save}>
        <label>Work email<input type="email" required disabled={!!member} value={form.email} onChange={set("email")} autoComplete="off" /></label>
        <label>Full name<input required minLength={2} value={form.full_name} onChange={set("full_name")} autoComplete="off" /></label>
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
          <label>Exotel user ID<input className="mono" value={form.telephony_agent_id} onChange={set("telephony_agent_id")} /></label>
        )}
        <div className="row-actions">
          <button className="primary" disabled={saving}>{member ? "Save changes" : "Add staff member"}</button>
          <button type="button" className="secondary" onClick={onClose}>Cancel</button>
        </div>
      </form>
      {member && onResetMfa && (
        <div className="hint warn">
          <KeyRound aria-hidden="true" />
          <span>Lost their phone? Reset the authenticator and {member.full_name} sets it up again at their next sign-in.</span>
          <button type="button" className="small" onClick={onResetMfa}>Reset authenticator</button>
        </div>
      )}
    </div>
  );
}
