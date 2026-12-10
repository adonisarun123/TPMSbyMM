import { useCallback, useEffect, useState } from "react";
import { ShieldAlert, ShieldCheck, ShieldX } from "lucide-react";
import { api, dateTimeOf, errorText, Grant } from "../api";
import { Alert, Empty, PageHead, Segmented } from "../ui";

const REASONS: Record<string, string> = {
  emergency_treatment: "Emergency treatment",
  patient_on_line: "Patient on the line",
  clinical_handover: "Clinical handover",
  other: "Other",
};
type Status = "pending" | "justified" | "not_justified";
const OUTCOME: Record<Status, { label: string; tone: string; icon: typeof ShieldAlert }> = {
  pending: { label: "Waiting for review", tone: "warn", icon: ShieldAlert },
  justified: { label: "Justified", tone: "ok", icon: ShieldCheck },
  not_justified: { label: "Not justified", tone: "danger", icon: ShieldX },
};
const EMPTY: Record<Status, string> = {
  pending: "No emergency access is waiting for review",
  justified: "No accesses marked justified yet",
  not_justified: "No accesses marked not justified",
};

export default function Reviews() {
  const [status, setStatus] = useState<Status>("pending");
  const [rows, setRows] = useState<Grant[]>();
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const load = useCallback(() => {
    setRows(undefined);
    api.grants(status).then(setRows).catch((e) => setError(errorText(e)));
  }, [status]);
  useEffect(load, [load]);

  async function review(id: string, outcome: "justified" | "not_justified") {
    setError(undefined);
    setBusy(id);
    try { await api.reviewGrant(id, outcome, notes[id] ?? ""); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(undefined); }
  }

  const list = rows ?? [];
  return (
    <section>
      <PageHead title="Break-glass reviews"
        description="Each time someone opened a restricted record in an emergency. Review each one within one working day.">
        <Segmented label="Show" value={status} onChange={(s) => { setError(undefined); setStatus(s); }} options={[
          { value: "pending", label: "Waiting" }, { value: "justified", label: "Justified" }, { value: "not_justified", label: "Not justified" },
        ]} />
      </PageHead>
      {error && <Alert>{error}</Alert>}
      {rows && list.length === 0 ? (
        <Empty icon={ShieldCheck} title={EMPTY[status]} />
      ) : (
        <ul className="card-list">
          {list.map((g) => {
            const outcome = OUTCOME[(g.review_status as Status)] ?? OUTCOME[status];
            const Icon = outcome.icon;
            return (
              <li key={g.id} className="card">
                <div className="card-head">
                  <span className={`kind-icon ${outcome.tone}`} aria-hidden="true"><Icon /></span>
                  <div className="card-title">
                    <h3>{g.staff_name} opened <span className="code">{g.patient_mrn}</span></h3>
                    <span className="card-sub">{dateTimeOf(g.granted_at)} · access until {dateTimeOf(g.expires_at)}</span>
                  </div>
                  <span className={`badge ${outcome.tone}`}>{outcome.label}</span>
                </div>
                <div className="card-body">
                  <dl className="meta-grid">
                    <div><dt>Reason given</dt><dd>{REASONS[g.reason_code] ?? g.reason_code}</dd></div>
                    {g.review_note && <div><dt>Reviewer's note</dt><dd>{g.review_note}</dd></div>}
                  </dl>
                  {g.reason_text && <blockquote className="quote">{g.reason_text}</blockquote>}
                </div>
                {status === "pending" && (
                  <div className="card-foot">
                    <input className="grow" aria-label={`Review note for ${g.staff_name}'s access`} placeholder="Note (optional)" value={notes[g.id] ?? ""}
                      maxLength={1000} onChange={(e) => setNotes({ ...notes, [g.id]: e.target.value })} />
                    <button className="small primary" disabled={busy === g.id} aria-label={`Justified: ${g.staff_name} opening ${g.patient_mrn}`}
                      onClick={() => review(g.id, "justified")}>
                      <ShieldCheck aria-hidden="true" />Justified</button>
                    <button className="small danger-outline" disabled={busy === g.id} aria-label={`Not justified: ${g.staff_name} opening ${g.patient_mrn}`}
                      onClick={() => review(g.id, "not_justified")}>
                      <ShieldX aria-hidden="true" />Not justified</button>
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
