import { useCallback, useEffect, useState } from "react";
import { CalendarClock, Eye, FileCheck2, Info, MessageSquareWarning, PencilLine, Trash2, type LucideIcon } from "lucide-react";
import { api, dateOf, dateTimeOf, DataRequestKind, DataRequestRow, errorText } from "../api";
import { Alert, Empty, PageHead, Segmented, Stats } from "../ui";

export const KIND_NAMES: Record<DataRequestKind, string> = {
  access: "See their data", correction: "Correction", erasure: "Erasure", grievance: "Grievance",
};
const KIND_ICONS: Record<DataRequestKind, { icon: LucideIcon; tone: string }> = {
  access: { icon: Eye, tone: "info" }, correction: { icon: PencilLine, tone: "" },
  erasure: { icon: Trash2, tone: "danger" }, grievance: { icon: MessageSquareWarning, tone: "warn" },
};

const ASKED_FROM: Record<string, string> = {
  self: "Patient's own phone", guardian: "Guardian's phone", family: "Family member's phone", caretaker: "Caretaker's phone",
};

// What "done" means for each kind; shown next to the buttons so the officer knows what happens.
const DONE_MEANS: Record<DataRequestKind, string> = {
  access: "Releasing lets the phone that asked view this patient's data on the website for 30 days. Check the relation first: a phone that is not the patient's own or a guardian's needs proof of identity.",
  correction: "Ask the front desk to correct the record (Patients → the patient → Correct details) with this reference as the reason, then complete.",
  erasure: "Follow the erasure runbook: withdraw consent and stop messages; records the hospital must keep by law stay. Say what was kept and why.",
  grievance: "Say what was done about the complaint.",
};
const STATUS: Record<string, { label: string; tone: string }> = {
  open: { label: "New", tone: "warn" }, in_progress: { label: "In progress", tone: "info" },
  done: { label: "Completed", tone: "ok" }, rejected: { label: "Declined", tone: "danger" },
};

const DAY = 86400000;
const daysLeft = (iso: string) => Math.ceil((new Date(iso).getTime() - Date.now()) / DAY);

function Due({ row }: { row: DataRequestRow }) {
  if (row.resolution) return null;
  const left = daysLeft(row.due_at);
  const text = row.overdue ? `Overdue since ${dateOf(row.due_at)}`
    : left <= 0 ? `Due today` : `Due ${dateOf(row.due_at)} · ${left} day${left === 1 ? "" : "s"} left`;
  return <span className={`due ${row.overdue ? "late" : left <= 7 ? "soon" : ""}`}><CalendarClock aria-hidden="true" />{text}</span>;
}

export default function DataRequests() {
  const [state, setState] = useState<"open" | "closed">("open");
  const [rows, setRows] = useState<DataRequestRow[]>();
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const load = useCallback(() => {
    setRows(undefined);
    api.dataRequests(state).then(setRows).catch((e) => setError(errorText(e)));
  }, [state]);
  useEffect(load, [load]);

  async function decide(id: string, status: "in_progress" | "done" | "rejected") {
    setError(undefined);
    setBusy(id);
    try { await api.decideDataRequest(id, status, notes[id]); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(undefined); }
  }

  const list = rows ?? [];
  return (
    <section>
      <PageHead title="Data requests"
        description="Patients' requests under the DPDP Act, and grievances, with the earliest due date first. The patient reads your resolution on the booking website.">
        <Segmented label="Show" value={state} onChange={(s) => { setError(undefined); setState(s); }}
          options={[{ value: "open", label: "Open" }, { value: "closed", label: "Closed" }]} />
      </PageHead>
      {state === "open" && rows && (
        <Stats label="Open requests" items={[
          { label: "Open", value: list.length },
          { label: "Overdue", value: list.filter((r) => r.overdue).length, tone: "danger" },
          { label: "Due within 7 days", value: list.filter((r) => !r.overdue && daysLeft(r.due_at) <= 7).length, tone: "warn" },
          { label: "In progress", value: list.filter((r) => r.status === "in_progress").length, tone: "info" },
        ]} />
      )}
      {error && <Alert>{error}</Alert>}
      {rows && list.length === 0 ? (
        <Empty icon={FileCheck2} title={state === "open" ? "No open requests" : "No closed requests yet"}>
          {state === "open" ? "Requests made on the website or logged at the desk appear here." : undefined}
        </Empty>
      ) : (
        <ul className="card-list">
          {list.map((r) => {
            const kind = KIND_ICONS[r.kind];
            const status = STATUS[r.status] ?? { label: r.status, tone: "" };
            const note = notes[r.id] ?? "";
            return (
              <li key={r.id} className={`card${r.overdue ? " attention" : ""}`}>
                <div className="card-head">
                  <span className={`kind-icon ${kind.tone}`} aria-hidden="true"><kind.icon /></span>
                  <div className="card-title">
                    <h3>{KIND_NAMES[r.kind]} <span className="code">{r.reference}</span></h3>
                    <Due row={r} />
                  </div>
                  <span className={`badge ${r.overdue ? "danger" : status.tone}`}>{r.overdue ? "Overdue" : status.label}</span>
                </div>
                <div className="card-body">
                  <dl className="meta-grid">
                    <div><dt>Received</dt><dd>{dateTimeOf(r.received_at)}</dd></div>
                    <div><dt>Through</dt><dd>{r.channel === "web" ? "Website" : `Desk (${r.raised_by ?? "staff"})`}</dd></div>
                    <div><dt>Patient</dt><dd>{r.patient_mrn ? <span className="mono">{r.patient_mrn}</span> : "Not matched"}</dd></div>
                    <div><dt>Asked from</dt><dd>{r.relation ? `${ASKED_FROM[r.relation] ?? `${r.relation[0].toUpperCase()}${r.relation.slice(1)}'s phone`} ` : ""}<span className="mono">{r.phone_masked}</span></dd></div>
                    {r.handled_by && <div><dt>Handled by</dt><dd>{r.handled_by}</dd></div>}
                  </dl>
                  <blockquote className="quote">{r.details}</blockquote>
                  {r.resolution ? (
                    <div className="hint">
                      <Info aria-hidden="true" />
                      <span><strong>{status.label}{r.resolved_at && ` on ${dateOf(r.resolved_at)}`}:</strong> {r.resolution}</span>
                    </div>
                  ) : (
                    <>
                      <p className="hint"><Info aria-hidden="true" /><span>{DONE_MEANS[r.kind]}</span></p>
                      <label>Resolution the patient will read
                        <textarea rows={3} maxLength={2000} value={note} placeholder="At least 5 characters"
                          onChange={(e) => setNotes({ ...notes, [r.id]: e.target.value })} />
                      </label>
                    </>
                  )}
                </div>
                {!r.resolution && (
                  <div className="card-foot">
                    {r.status === "open" && <button className="small" disabled={busy === r.id} onClick={() => decide(r.id, "in_progress")}>Mark in progress</button>}
                    <span className="spacer" />
                    <button className="small danger-outline" disabled={note.trim().length < 5 || busy === r.id}
                      onClick={() => decide(r.id, "rejected")}>Decline</button>
                    <button className="small primary" disabled={note.trim().length < 5 || busy === r.id}
                      onClick={() => decide(r.id, "done")}>{r.kind === "access" ? "Release data" : "Complete"}</button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
