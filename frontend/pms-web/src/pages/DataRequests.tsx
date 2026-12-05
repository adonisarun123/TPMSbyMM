import { useCallback, useEffect, useState } from "react";
import { api, dateOf, dateTimeOf, DataRequestKind, DataRequestRow, errorText } from "../api";

export const KIND_NAMES: Record<DataRequestKind, string> = {
  access: "See their data", correction: "Correction", erasure: "Erasure", grievance: "Grievance",
};

const ASKED_FROM: Record<string, string> = {
  self: "the patient's own phone", guardian: "a guardian's phone", family: "a family member's phone",
  caretaker: "a caretaker's phone",
};

// What "done" means for each kind; shown next to the buttons so the officer knows what happens.
const DONE_MEANS: Record<DataRequestKind, string> = {
  access: "Releasing lets the phone that asked view this patient's data on the website for 30 days. Check the relation first: a phone that is not the patient's own or a guardian's needs proof of identity.",
  correction: "Ask the front desk to correct the record (Patients → the patient → Correct details) with this reference as the reason, then complete.",
  erasure: "Follow the erasure runbook: withdraw consent and stop messages; records the hospital must keep by law stay. Say what was kept and why.",
  grievance: "Say what was done about the complaint.",
};

export default function DataRequests() {
  const [state, setState] = useState<"open" | "closed">("open");
  const [rows, setRows] = useState<DataRequestRow[]>([]);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState<string>();
  const load = useCallback(() => { api.dataRequests(state).then(setRows).catch((e) => setError(errorText(e))); }, [state]);
  useEffect(load, [load]);

  async function decide(id: string, status: "in_progress" | "done" | "rejected") {
    setError(undefined);
    try { await api.decideDataRequest(id, status, notes[id]); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <header className="page-head">
        <h1>Data requests</h1>
        <select aria-label="Show" value={state} onChange={(e) => setState(e.target.value as typeof state)}>
          <option value="open">Open</option>
          <option value="closed">Closed</option>
        </select>
      </header>
      <p className="muted">Patients' requests under the DPDP Act and grievances, oldest due date first. The patient reads your resolution on the booking website.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {rows.length === 0 ? <p className="empty">Nothing here.</p> : (
        <div className="requests">
          {rows.map((r) => (
            <article className="panel request" key={r.id}>
              <div className="request-head">
                <h2>{KIND_NAMES[r.kind]} <span className="mono muted">{r.reference}</span></h2>
                <span className={`chip ${r.overdue ? "cancelled" : r.status === "done" ? "confirmed" : "booked"}`}>
                  {r.overdue ? "overdue" : r.status.replace("_", " ")}
                </span>
              </div>
              <dl className="facts">
                <dt>Received</dt><dd>{dateTimeOf(r.received_at)} · {r.channel === "web" ? "website" : `desk (${r.raised_by ?? "staff"})`}</dd>
                <dt>Due</dt><dd>{dateOf(r.due_at)}</dd>
                <dt>Patient</dt><dd>{r.patient_mrn ? <span className="mono">{r.patient_mrn}</span> : "—"}{r.relation && ` · asked from ${ASKED_FROM[r.relation] ?? `a ${r.relation}'s phone`} ${r.phone_masked}`}</dd>
                {r.handled_by && <><dt>Handled by</dt><dd>{r.handled_by}</dd></>}
              </dl>
              <blockquote className="request-text">{r.details}</blockquote>
              {r.resolution ? (
                <p><strong>Resolution ({r.status}, {r.resolved_at && dateOf(r.resolved_at)}):</strong> {r.resolution}</p>
              ) : (
                <>
                  <p className="muted">{DONE_MEANS[r.kind]}</p>
                  <label>Resolution the patient will read
                    <textarea rows={3} maxLength={2000} value={notes[r.id] ?? ""}
                      onChange={(e) => setNotes({ ...notes, [r.id]: e.target.value })} />
                  </label>
                  <div className="row-actions">
                    {r.status === "open" && <button className="small" onClick={() => decide(r.id, "in_progress")}>Start</button>}
                    <button className="small primary" disabled={(notes[r.id] ?? "").trim().length < 5}
                      onClick={() => decide(r.id, "done")}>{r.kind === "access" ? "Release data" : "Complete"}</button>
                    <button className="small danger-outline" disabled={(notes[r.id] ?? "").trim().length < 5}
                      onClick={() => decide(r.id, "rejected")}>Decline</button>
                  </div>
                </>
              )}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
