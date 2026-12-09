import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Plus, Search, UserRoundSearch } from "lucide-react";
import { api, dateOf, errorText, PatientSummary } from "../api";
import { initials } from "../people";

export default function Patients({ canCreate }: { canCreate: boolean }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<PatientSummary[] | null>(null);
  const [error, setError] = useState<string>();
  const [adding, setAdding] = useState(false);

  async function search(e: React.FormEvent) {
    e.preventDefault();
    setError(undefined);
    try { setRows(await api.searchPatients(q.trim())); } catch (err) { setError(errorText(err)); }
  }

  return (
    <section>
      <header className="page-head">
        <div>
          <h1>Patients</h1>
          <p className="muted">Find a patient by name, hospital number or mobile number. Every search is recorded.</p>
        </div>
        {canCreate && <button className="primary" onClick={() => setAdding(true)}><Plus aria-hidden="true" />New patient</button>}
      </header>
      <form className="search" onSubmit={search}>
        <div className="search-field">
          <Search aria-hidden="true" />
          <input aria-label="Search" placeholder="Name, hospital number (P100001) or mobile number" value={q}
            onChange={(e) => setQ(e.target.value)} minLength={2} required />
        </div>
        <button className="primary">Search</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      {!rows && !adding && (
        <div className="empty"><UserRoundSearch aria-hidden="true" /><strong>Search for a patient</strong><span>Results show the hospital number and the last four digits of each phone.</span></div>
      )}
      {rows && (rows.length === 0 ? <div className="empty"><UserRoundSearch aria-hidden="true" /><strong>No patients found</strong><span>Check the spelling, or search by mobile number.</span></div> : (
        <table className="table">
          <thead><tr><th>Name</th><th>Hospital no.</th><th>Date of birth</th><th>Phone</th></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td><span className="person"><span className="avatar sm" aria-hidden="true">{initials(p.full_name)}</span>
                  <Link to={`/patients/${p.id}`}>{p.full_name}</Link>{p.restricted && <span className="chip restricted-chip">Restricted</span>}</span></td>
                <td className="mono">{p.mrn}</td>
                <td>{p.date_of_birth ? dateOf(p.date_of_birth) : "—"}</td>
                <td className="mono">{p.phones_masked.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ))}
      {adding && <NewPatient onClose={() => setAdding(false)} />}
    </section>
  );
}

function NewPatient({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const [form, setForm] = useState({ full_name: "", date_of_birth: "", sex: "unknown", preferred_language: "en", phone: "", relation: "self" });
  const [error, setError] = useState<string>();
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [key]: e.target.value });

  return (
    <div className="panel">
      <h2>New patient</h2>
      <p className="muted">If the same name and date of birth are already linked to this phone, the existing record is used.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <form className="grid-form" onSubmit={async (e) => {
        e.preventDefault();
        try { navigate(`/patients/${(await api.createPatient(form)).id}`); } catch (err) { setError(errorText(err)); }
      }}>
        <label>Full name<input required minLength={2} value={form.full_name} onChange={set("full_name")} /></label>
        <label>Date of birth<input type="date" required value={form.date_of_birth} onChange={set("date_of_birth")} /></label>
        <label>Sex
          <select value={form.sex} onChange={set("sex")}>
            <option value="unknown">Not stated</option><option value="female">Female</option>
            <option value="male">Male</option><option value="other">Other</option>
          </select>
        </label>
        <label>Message language
          <select value={form.preferred_language} onChange={set("preferred_language")}>
            <option value="en">English</option><option value="hi">Hindi</option>
          </select>
        </label>
        <label>Mobile number<input required inputMode="tel" value={form.phone} onChange={set("phone")} /></label>
        <label>Phone belongs to
          <select value={form.relation} onChange={set("relation")}>
            <option value="self">The patient</option><option value="guardian">Parent or guardian</option>
            <option value="family">Family member</option><option value="caretaker">Caretaker</option>
          </select>
        </label>
        <div className="row-actions">
          <button className="primary">Save patient</button>
          <button type="button" className="link" onClick={onClose}>Close</button>
        </div>
      </form>
    </div>
  );
}
