import { Fragment, useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Filter, ScrollText, ShieldAlert } from "lucide-react";
import { api, AuditEntry, dateOf, errorText, timeOf } from "../api";
import { Alert, Empty, PageHead } from "../ui";

const ACTOR_NAMES: Record<string, string> = { staff: "Staff", patient: "Patient", system: "System" };
const NO_FILTERS = { action: "", patient_id: "", actor_id: "" };

export default function Audit() {
  const [filters, setFilters] = useState(NO_FILTERS);
  const [rows, setRows] = useState<AuditEntry[]>();
  const [open, setOpen] = useState<number>();
  const [error, setError] = useState<string>();
  const load = useCallback((f: typeof NO_FILTERS) => {
    setError(undefined);
    api.audit(f).then(setRows).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => { load(NO_FILTERS); }, [load]);

  const filtered = Object.values(filters).some((v) => v.trim());
  const set = (key: keyof typeof NO_FILTERS) => (e: React.ChangeEvent<HTMLInputElement>) => setFilters({ ...filters, [key]: e.target.value });
  const list = rows ?? [];
  return (
    <section>
      <PageHead title="Audit log"
        description="Every change to patient data and every time someone viewed it, newest first. Entries can't be edited; every 5 minutes they are sealed into locked storage." />
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); load(filters); }}>
        <label>Action<input value={filters.action} placeholder="e.g. patient.viewed" onChange={set("action")} /></label>
        <label>Patient ID<input className="mono" value={filters.patient_id} onChange={set("patient_id")} /></label>
        <label>Staff ID<input className="mono" value={filters.actor_id} onChange={set("actor_id")} /></label>
        <div className="row-actions">
          <button className="primary"><Filter aria-hidden="true" />Filter</button>
          {filtered && <button type="button" className="secondary" onClick={() => { setFilters(NO_FILTERS); load(NO_FILTERS); }}>Clear</button>}
        </div>
      </form>
      {error && <Alert>{error}</Alert>}
      {rows && list.length === 0 ? (
        <Empty icon={ScrollText} title={filtered ? "No entries match these filters" : "No entries yet"} />
      ) : list.length > 0 && (
        <>
          <p className="result-count">Showing the latest {list.length} entr{list.length === 1 ? "y" : "ies"}</p>
          <table className="table dense">
            <thead><tr><th><span className="sr-only">Details</span></th><th>#</th><th>When</th><th>Who</th><th>Action</th><th>On</th><th>IP address</th></tr></thead>
            <tbody>
              {list.map((r) => {
                const shown = open === r.id;
                const hasDetails = Object.keys(r.details ?? {}).length > 0 || !!r.grant_id;
                return (
                  <Fragment key={r.id}>
                    <tr>
                      <td>
                        {hasDetails && (
                          <button className="icon-btn" aria-expanded={shown} aria-label={`${shown ? "Hide" : "Show"} details of entry ${r.id}`}
                            onClick={() => setOpen(shown ? undefined : r.id)}>
                            {shown ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
                          </button>
                        )}
                      </td>
                      <td className="num muted">{r.id}</td>
                      <td className="num">{timeOf(r.occurred_at)}<span className="sub">{dateOf(r.occurred_at)}</span></td>
                      <td>{r.actor_name ?? ACTOR_NAMES[r.actor_type] ?? r.actor_type}
                        {r.actor_id && <span className="sub mono" title={r.actor_id}>{r.actor_name ? "Staff · " : ""}{r.actor_id.slice(0, 8)}</span>}</td>
                      <td>
                        <span className="code">{r.action}</span>
                        {r.grant_id && <span className="badge warn audit-grant" title={`Break-glass grant ${r.grant_id}`}>
                          <ShieldAlert aria-hidden="true" />Break-glass</span>}
                      </td>
                      <td>{r.entity_type ?? "—"}{r.entity_id && <span className="sub mono" title={r.entity_id}>{r.entity_id.slice(0, 8)}</span>}</td>
                      <td className="mono">{r.ip ?? "—"}</td>
                    </tr>
                    {shown && (
                      <tr className="details-row">
                        <td />
                        <td colSpan={6}><pre className="details">{JSON.stringify(r.grant_id ? { grant_id: r.grant_id, ...r.details } : r.details, null, 2)}</pre></td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
