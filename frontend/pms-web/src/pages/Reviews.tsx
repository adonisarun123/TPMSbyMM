import { useCallback, useEffect, useState } from "react";
import { api, dateTimeOf, errorText, Grant } from "../api";

const REASONS: Record<string, string> = {
  emergency_treatment: "Emergency treatment",
  patient_on_line: "Patient on the line",
  clinical_handover: "Clinical handover",
  other: "Other",
};

export default function Reviews() {
  const [status, setStatus] = useState<"pending" | "justified" | "not_justified">("pending");
  const [rows, setRows] = useState<Grant[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string>();
  const load = useCallback(() => { api.grants(status).then(setRows).catch((e) => setError(errorText(e))); }, [status]);
  useEffect(load, [load]);

  async function review(id: string, outcome: "justified" | "not_justified") {
    setError(undefined);
    try { await api.reviewGrant(id, outcome, notes[id] ?? ""); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Break-glass reviews</h1>
        <select aria-label="Show" value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
          <option value="pending">Waiting for review</option>
          <option value="justified">Justified</option>
          <option value="not_justified">Not justified</option>
        </select>
      </header>
      <p className="muted">Each emergency access to a restricted record. Review within one working day.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {rows.length === 0 ? <p className="empty">Nothing here.</p> : (
        <table className="table">
          <thead><tr><th>When</th><th>Staff</th><th>Patient</th><th>Reason</th>{status === "pending" ? <th /> : <th>Note</th>}</tr></thead>
          <tbody>
            {rows.map((g) => (
              <tr key={g.id}>
                <td>{dateTimeOf(g.granted_at)}<span className="sub">until {dateTimeOf(g.expires_at)}</span></td>
                <td>{g.staff_name}</td>
                <td className="mono">{g.patient_mrn}</td>
                <td>{REASONS[g.reason_code] ?? g.reason_code}<span className="sub">{g.reason_text}</span></td>
                {status === "pending" ? (
                  <td className="review">
                    <input aria-label="Review note" placeholder="Note" value={notes[g.id] ?? ""}
                      onChange={(e) => setNotes({ ...notes, [g.id]: e.target.value })} />
                    <button className="small" onClick={() => review(g.id, "justified")}>Justified</button>
                    <button className="small danger-outline" onClick={() => review(g.id, "not_justified")}>Not justified</button>
                  </td>
                ) : <td>{g.review_note || "—"}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
