import { useEffect, useState } from "react";
import { api, errorText, StaffMember } from "../api";

export default function Staff() {
  const [rows, setRows] = useState<StaffMember[]>([]);
  const [error, setError] = useState<string>();
  useEffect(() => { api.staff().then(setRows).catch((e) => setError(errorText(e))); }, []);

  return (
    <section>
      <header className="page-head"><h1>Staff</h1></header>
      <p className="muted">Accounts are created in AWS Cognito and linked here. Admins manage staff and settings and can't see patient data.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <table className="table">
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th></tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.id}>
              <td>{s.full_name}</td><td className="mono">{s.email}</td><td>{s.role.replace("_", " ").toLowerCase()}</td>
              <td><span className={s.is_active ? "chip confirmed" : "chip cancelled"}>{s.is_active ? "active" : "disabled"}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
