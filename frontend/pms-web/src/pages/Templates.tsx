import { useCallback, useEffect, useRef, useState } from "react";
import { api, dateOf, errorText, Role, TemplateCatalogue, TemplateVersion } from "../api";

const CHANNEL_NAMES: Record<string, string> = { whatsapp: "WhatsApp", sms: "SMS" };
const LANGUAGE_NAMES: Record<string, string> = { en: "English", hi: "Hindi" };
export const PURPOSE_NAMES: Record<string, string> = {
  appointment_reminders: "Appointment service",
  follow_up_care: "Follow-up care",
  service_updates: "Replies to the patient",
  authentication: "Sign-in codes",
};
const PURPOSE_HINTS: Record<string, string> = {
  appointment_reminders: "Confirmations, reminders, directions, preparation and delays. Needs the patient's consent to appointment messages.",
  follow_up_care: "After a visit. Needs separate consent to follow-up messages.",
};
const SENDER_NAMES: Record<string, string> = { SUPERVISOR: "Supervisors", AGENT: "Agents", FRONT_DESK: "Front desk", DOCTOR: "Doctors" };
const STATUS: Record<string, { label: string; chip: string }> = {
  draft: { label: "Draft", chip: "booked" },
  in_review: { label: "Waiting for review", chip: "booked" },
  approved: { label: "Approved, waiting for Meta / DLT", chip: "confirmed" },
  active: { label: "In use", chip: "completed" },
  retired: { label: "Retired", chip: "cancelled" },
  discarded: { label: "Discarded", chip: "cancelled" },
};
const WORKING = ["draft", "in_review", "approved"];
const nameOf = (v: TemplateVersion) => v.description || v.key.replace(/_/g, " ");
const sameSlot = (a: TemplateVersion, b: TemplateVersion) => a.key === b.key && a.channel === b.channel && a.language === b.language;

type Editing = {
  id?: string; key: string; channel: string; language: string; body: string; purpose: string; send_roles: Role[];
  description: string; isNew: boolean;
};

export default function Templates({ role }: { role: Role }) {
  const isMaker = role === "ADMIN";
  const isChecker = role === "AUDITOR";
  const [versions, setVersions] = useState<TemplateVersion[]>([]);
  const [catalogue, setCatalogue] = useState<TemplateCatalogue>();
  const [editing, setEditing] = useState<Editing>();
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();

  const load = useCallback(() => {
    Promise.all([api.templates(), api.templateCatalogue()])
      .then(([v, c]) => { setVersions(v); setCatalogue(c); })
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, done: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  const working = versions.filter((v) => WORKING.includes(v.status));
  const active = versions.filter((v) => v.status === "active");
  const past = versions.filter((v) => v.status === "retired" || v.status === "discarded");
  const toReview = working.filter((v) => v.status === "in_review");
  const others = isChecker ? working.filter((v) => v.status !== "in_review") : working;

  function edit(v: TemplateVersion) {
    setEditing({ id: v.id, key: v.key, channel: v.channel, language: v.language, body: v.body, purpose: v.purpose,
      send_roles: v.send_roles, description: v.description ?? "", isNew: false });
  }
  function newVersion(v: TemplateVersion) {
    setEditing({ key: v.key, channel: v.channel, language: v.language, body: v.body, purpose: v.purpose,
      send_roles: v.send_roles, description: v.description ?? "", isNew: false });
  }

  return (
    <section>
      <header className="page-head">
        <h1>Message templates</h1>
        {isMaker && !editing && (
          <button className="primary" onClick={() => setEditing({ key: "", channel: "whatsapp", language: "en", body: "",
            purpose: "appointment_reminders", send_roles: [], description: "", isNew: true })}>New template</button>
        )}
      </header>
      <p className="muted">
        An admin drafts the wording, an auditor checks and approves it, then it is registered with Meta (WhatsApp)
        or on DLT (SMS). Patients only get it after the admin turns it on with the reference the provider issued.
        Approved wording can't be changed; write a new version instead.
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="ok" role="status">{notice}</p>}

      {editing && catalogue && (
        <Editor catalogue={catalogue} initial={editing}
          inUse={active.find((a) => a.key === editing.key && a.channel === editing.channel && a.language === editing.language)}
          onCancel={() => setEditing(undefined)}
          onSaved={(v) => { setEditing(undefined); setNotice(`Saved ${nameOf(v)} v${v.version} as a draft. Send it for review when it's ready.`); load(); }} />
      )}

      {isChecker && (
        <>
          <h2>Waiting for your review</h2>
          {toReview.length === 0 ? <p className="empty">Nothing to review.</p> : (
            <div className="requests">
              {toReview.map((v) => (
                <VersionCard key={v.id} v={v} replaces={active.find((a) => sameSlot(a, v))}>
                  <ReviewBox onDecide={(approve, note, checked) => act(
                    () => api.reviewTemplate(v.id, { approve, note, checked_for_health_information: checked }),
                    approve ? `Approved ${nameOf(v)} v${v.version}. The admin registers it with ${v.channel === "sms" ? "DLT" : "Meta"} next.`
                      : `Sent ${nameOf(v)} v${v.version} back with your note.`)} />
                </VersionCard>
              ))}
            </div>
          )}
        </>
      )}

      {others.length > 0 && (
        <>
          <h2>Being worked on</h2>
          <div className="requests">
            {others.map((v) => (
              <VersionCard key={v.id} v={v} replaces={active.find((a) => sameSlot(a, v))}>
                {isMaker && v.status === "draft" && (
                  <div className="row-actions">
                    <button className="small primary" onClick={() => act(() => api.templateAction(v.id, "submit"),
                      `Sent ${nameOf(v)} v${v.version} to the auditor for review.`)}>Send for review</button>
                    <button className="small" onClick={() => edit(v)}>Edit</button>
                    <button className="small danger-outline" onClick={() => act(() => api.templateAction(v.id, "discard"),
                      `Discarded ${nameOf(v)} v${v.version}.`)}>Discard</button>
                  </div>
                )}
                {isMaker && v.status === "in_review" && (
                  <div className="row-actions">
                    <span className="muted">With the auditor.</span>
                    <button className="small danger-outline" onClick={() => act(() => api.templateAction(v.id, "discard"),
                      `Discarded ${nameOf(v)} v${v.version}.`)}>Withdraw and discard</button>
                  </div>
                )}
                {isMaker && v.status === "approved" && (
                  <ActivateBox v={v} onActivate={(ref) => act(() => api.activateTemplate(v.id, ref),
                    `${nameOf(v)} v${v.version} is now in use.`)}
                    onDiscard={() => act(() => api.templateAction(v.id, "discard"), `Discarded ${nameOf(v)} v${v.version}.`)} />
                )}
              </VersionCard>
            ))}
          </div>
        </>
      )}

      <h2>In use</h2>
      {active.length === 0 ? <p className="empty">No templates in use.</p> : (
        <table className="table">
          <thead><tr><th>Template</th><th>Channel</th><th>Language</th><th>For</th><th>Sent by hand by</th><th>Since</th>{isMaker && <th />}</tr></thead>
          <tbody>
            {active.map((v) => (
              <tr key={v.id}>
                <td>{nameOf(v)}<span className="sub mono">{v.key} v{v.version} · {v.provider_template_id}</span></td>
                <td>{CHANNEL_NAMES[v.channel]}</td>
                <td>{LANGUAGE_NAMES[v.language]}</td>
                <td>{PURPOSE_NAMES[v.purpose] ?? v.purpose}</td>
                <td>{v.send_roles.length ? v.send_roles.map((r) => SENDER_NAMES[r]).join(", ") : <span className="muted">System only</span>}</td>
                <td>{v.activated_at ? dateOf(v.activated_at) : "—"}</td>
                {isMaker && (
                  <td className="actions">
                    {!working.some((w) => sameSlot(w, v)) && !editing && <button className="small" onClick={() => newVersion(v)}>New version</button>}
                    {!v.is_system && <button className="small danger-outline" onClick={() => act(() => api.templateAction(v.id, "retire"),
                      `Retired ${nameOf(v)}. It can no longer be sent.`)}>Retire</button>}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {past.length > 0 && (
        <details className="table-view">
          <summary>Earlier versions ({past.length})</summary>
          <table className="table dense">
            <thead><tr><th>Template</th><th>Channel</th><th>Language</th><th>Status</th><th>Reviewed by</th><th>Until</th></tr></thead>
            <tbody>
              {past.map((v) => (
                <tr key={v.id}>
                  <td>{nameOf(v)}<span className="sub mono">{v.key} v{v.version}</span></td>
                  <td>{CHANNEL_NAMES[v.channel]}</td>
                  <td>{LANGUAGE_NAMES[v.language]}</td>
                  <td>{STATUS[v.status].label}</td>
                  <td>{v.reviewed_by ?? "—"}</td>
                  <td>{v.retired_at ? dateOf(v.retired_at) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </section>
  );
}

function VersionCard({ v, replaces, children }: { v: TemplateVersion; replaces?: TemplateVersion; children?: React.ReactNode }) {
  return (
    <article className="panel request">
      <div className="request-head">
        <h2>{nameOf(v)} <span className="mono muted">v{v.version}</span></h2>
        <span className={`chip ${STATUS[v.status].chip}`}>{STATUS[v.status].label}</span>
      </div>
      <dl className="facts">
        <dt>Template</dt><dd><span className="mono">{v.key}</span> · {CHANNEL_NAMES[v.channel]} · {LANGUAGE_NAMES[v.language]}</dd>
        <dt>For</dt><dd>{PURPOSE_NAMES[v.purpose] ?? v.purpose}</dd>
        <dt>Sent by hand by</dt><dd>{v.send_roles.length ? v.send_roles.map((r) => SENDER_NAMES[r]).join(", ") : "No one (the system sends it)"}</dd>
        {v.buttons.length > 0 && <><dt>Buttons</dt><dd>{v.buttons.join(" · ")}</dd></>}
        <dt>Written by</dt><dd>{v.drafted_by ?? "—"}</dd>
        {v.reviewed_by && <><dt>{v.status === "draft" ? "Sent back by" : "Approved by"}</dt><dd>{v.reviewed_by}{v.reviewed_at && `, ${dateOf(v.reviewed_at)}`}</dd></>}
      </dl>
      {v.review_note && <p className={v.status === "draft" ? "error" : "muted"}><strong>Reviewer's note:</strong> {v.review_note}</p>}
      <blockquote className="request-text">{v.body}</blockquote>
      {replaces && (
        <p className="muted small-text"><strong>Replaces v{replaces.version}, in use now:</strong> {replaces.body}
          {replaces.send_roles.join() !== v.send_roles.join() && ` (sent by hand by ${replaces.send_roles.map((r) => SENDER_NAMES[r]).join(", ") || "no one"})`}</p>
      )}
      <p className="muted small-text">
        Registered as: <span className="mono">{v.provider_text}</span>
        {v.variables.length > 0 && <> · values: {v.variables.map((x, i) => `${v.channel === "whatsapp" ? `{{${i + 1}}}` : `#${i + 1}`} ${x.name} (up to ${x.max_len})`).join(", ")}</>}
      </p>
      {children}
    </article>
  );
}

function ReviewBox({ onDecide }: { onDecide: (approve: boolean, note: string, checked: boolean) => void }) {
  const [checked, setChecked] = useState(false);
  const [note, setNote] = useState("");
  return (
    <>
      <label className="check">
        <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
        <span>I checked it: it names no test, result, diagnosis or treatment; uses only the patient's first name; and names
          departments only through the value, never a sensitive one directly.</span>
      </label>
      <label>Note for the author (needed to send it back)
        <textarea rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <div className="row-actions">
        <button className="small primary" disabled={!checked} onClick={() => onDecide(true, note, checked)}>Approve</button>
        <button className="small danger-outline" disabled={note.trim().length < 5} onClick={() => onDecide(false, note, false)}>Send back</button>
      </div>
    </>
  );
}

function ActivateBox({ v, onActivate, onDiscard }: { v: TemplateVersion; onActivate: (ref: string) => void; onDiscard: () => void }) {
  const [ref, setRef] = useState("");
  const whatsapp = v.channel === "whatsapp";
  return (
    <>
      <p className="muted">
        {whatsapp
          ? "Submit the wording above to Meta in WhatsApp Manager (category Utility). When Meta approves it, enter the template name here."
          : "Register the wording above on your DLT portal under the hospital's header. When it is approved, enter the DLT template ID here."}
        {" "}If the provider rejects it, discard this version and draft a new one.
      </p>
      <div className="row-actions">
        <label className="inline">{whatsapp ? "Template name at Meta" : "DLT template ID"}
          <input value={ref} onChange={(e) => setRef(e.target.value)} className="mono"
            placeholder={whatsapp ? `${v.key}_v${v.version}` : "1107…"} />
        </label>
        <button className="small primary" disabled={!ref.trim()} onClick={() => onActivate(ref.trim())}>Turn on</button>
        <button className="small danger-outline" onClick={onDiscard}>Discard</button>
      </div>
    </>
  );
}

function Editor({ catalogue, initial, inUse, onCancel, onSaved }: {
  catalogue: TemplateCatalogue; initial: Editing; inUse?: TemplateVersion; onCancel: () => void;
  onSaved: (v: TemplateVersion) => void;
}) {
  const [form, setForm] = useState(initial);
  const [error, setError] = useState<string>();
  const box = useRef<HTMLTextAreaElement>(null);
  const system = catalogue.system_templates[form.key];
  const allowed = catalogue.contexts[system?.context ?? "appointment"] ?? [];
  const byHand = !catalogue.not_sent_by_hand.includes(form.key);
  const max = catalogue.max_body[form.channel] ?? 1024;
  const set = (patch: Partial<Editing>) => setForm((f) => ({ ...f, ...patch }));

  function insert(name: string) {
    const el = box.current;
    const token = `{${name}}`;
    const at = el ? el.selectionStart : form.body.length;
    const end = el ? el.selectionEnd : at;
    set({ body: form.body.slice(0, at) + token + form.body.slice(end) });
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(at + token.length, at + token.length); });
  }

  async function save() {
    setError(undefined);
    const body = { body: form.body, purpose: system ? null : form.purpose, send_roles: byHand ? form.send_roles : [],
      description: form.description || null };
    try {
      onSaved(form.id ? await api.editTemplate(form.id, body)
        : await api.draftTemplate({ ...body, key: form.key, channel: form.channel, language: form.language }));
    } catch (e) { setError(errorText(e)); }
  }

  const title = form.id ? "Edit draft" : form.isNew ? "New template" : "New version";
  return (
    <div className="panel">
      <h2>{title}{!form.isNew && <span className="mono muted"> {form.key} · {CHANNEL_NAMES[form.channel]} · {LANGUAGE_NAMES[form.language]}</span>}</h2>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="grid-form">
        {form.isNew && (
          <>
            <label>Key (lowercase, no spaces)
              <input className="mono" value={form.key} maxLength={40} placeholder="fasting_prep"
                onChange={(e) => set({ key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })} />
            </label>
            <label>Channel
              <select value={form.channel} onChange={(e) => set({ channel: e.target.value })}>
                <option value="whatsapp">WhatsApp</option><option value="sms">SMS</option>
              </select>
            </label>
            <label>Language
              <select value={form.language} onChange={(e) => set({ language: e.target.value })}>
                <option value="en">English</option><option value="hi">Hindi</option>
              </select>
            </label>
          </>
        )}
        <label>Name staff see
          <input value={form.description} maxLength={120} placeholder="Fasting before a morning visit"
            onChange={(e) => set({ description: e.target.value })} />
        </label>
        {system ? (
          <p className="muted">For: {PURPOSE_NAMES[system.purpose]} (the system sends this one; its purpose is fixed).</p>
        ) : (
          <label>For
            <select value={form.purpose} onChange={(e) => set({ purpose: e.target.value })}>
              <option value="appointment_reminders">{PURPOSE_NAMES.appointment_reminders}</option>
              <option value="follow_up_care">{PURPOSE_NAMES.follow_up_care}</option>
            </select>
            <span className="small-text muted">{PURPOSE_HINTS[form.purpose]}</span>
          </label>
        )}
      </div>
      <label>Wording ({form.body.length} of {max} characters)
        <textarea ref={box} rows={4} maxLength={max} value={form.body} onChange={(e) => set({ body: e.target.value })} />
      </label>
      <div className="values" role="group" aria-label="Insert a value">
        <span className="muted small-text">Insert a value:</span>
        {catalogue.variables.filter((v) => allowed.includes(v.name)).map((v) => (
          <button key={v.name} type="button" className="small mono" title={v.description} onClick={() => insert(v.name)}>{`{${v.name}}`}</button>
        ))}
      </div>
      <p className="muted small-text">
        No free text: every value is filled in by the system. Use the first name only, and {"{department}"}, which sends a
        sensitive department's public name. Never name a test, result, diagnosis or treatment.
        {form.channel === "whatsapp" && " WhatsApp refuses wording that starts or ends with a value."}
        {form.channel === "sms" && form.purpose === "follow_up_care" && " Follow-up SMS must say how to stop them (for example, call the hospital)."}
      </p>
      {byHand ? (
        <fieldset className="checks">
          <legend>Who can send it by hand from a patient's record</legend>
          {catalogue.send_roles.map((r) => (
            <label key={r} className="check">
              <input type="checkbox" checked={form.send_roles.includes(r)}
                onChange={(e) => set({ send_roles: e.target.checked ? [...form.send_roles, r] : form.send_roles.filter((x) => x !== r) })} />
              <span>{SENDER_NAMES[r]}</span>
            </label>
          ))}
        </fieldset>
      ) : <p className="muted">Only the system sends this message.</p>}
      {inUse && inUse.body === form.body.trim() && (
        <p className="muted">
          This is the wording already in use (v{inUse.version}). Save it only to register it again, for example
          to replace a placeholder DLT ID with the one issued; it still goes to the auditor.
        </p>
      )}
      <div className="row-actions">
        <button className="primary" disabled={form.body.trim().length < 10 || (form.isNew && form.key.length < 3)} onClick={save}>Save draft</button>
        <button className="link" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
