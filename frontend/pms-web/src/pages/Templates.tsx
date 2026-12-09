import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Info, MessageCircle, MessageSquareText, Pencil, Plus, Power, Send, Trash2, X } from "lucide-react";
import { api, dateOf, errorText, Role, TemplateCatalogue, TemplateVersion } from "../api";
import { Alert, Empty, PageHead, SectionHead, Stats } from "../ui";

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
const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "Draft", tone: "" },
  in_review: { label: "Waiting for review", tone: "warn" },
  approved: { label: "Approved, register with Meta / DLT", tone: "info" },
  active: { label: "In use", tone: "ok" },
  retired: { label: "Retired", tone: "" },
  discarded: { label: "Discarded", tone: "danger" },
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
      <PageHead title="Message templates"
        description="The wording of every WhatsApp and SMS message patients get. Approved wording can't be changed; write a new version instead.">
        {isMaker && !editing && (
          <button className="primary" onClick={() => setEditing({ key: "", channel: "whatsapp", language: "en", body: "",
            purpose: "appointment_reminders", send_roles: [], description: "", isNew: true })}><Plus aria-hidden="true" />New template</button>
        )}
      </PageHead>
      <ol className="process" aria-label="How a template goes live">
        <li><span><strong>Draft</strong>An admin writes the wording.</span></li>
        <li><span><strong>Review</strong>An auditor checks it carries no health details.</span></li>
        <li><span><strong>Register</strong>The admin registers it with Meta (WhatsApp) or on DLT (SMS).</span></li>
        <li><span><strong>In use</strong>The admin turns it on with the reference the provider issued.</span></li>
      </ol>
      <Stats label="Templates at a glance" items={[
        { label: "In use", value: active.length, tone: "ok" },
        { label: "Being worked on", value: working.length, tone: "info" },
        { label: "Waiting for review", value: toReview.length, tone: "warn" },
      ]} />
      {error && <Alert>{error}</Alert>}
      {notice && <Alert tone="ok">{notice}</Alert>}

      {editing && catalogue && (
        <Editor catalogue={catalogue} initial={editing}
          inUse={active.find((a) => a.key === editing.key && a.channel === editing.channel && a.language === editing.language)}
          onCancel={() => setEditing(undefined)}
          onSaved={(v) => { setEditing(undefined); setNotice(`Saved ${nameOf(v)} v${v.version} as a draft. Send it for review when it's ready.`); load(); }} />
      )}

      {isChecker && (
        <>
          <SectionHead title="Waiting for your review" count={toReview.length} />
          {toReview.length === 0 ? <Empty icon={MessageSquareText} title="Nothing to review" /> : (
            <ul className="card-list">
              {toReview.map((v) => (
                <VersionCard key={v.id} v={v} replaces={active.find((a) => sameSlot(a, v))}
                  actions={<ReviewBox onDecide={(approve, note, checked) => act(
                    () => api.reviewTemplate(v.id, { approve, note, checked_for_health_information: checked }),
                    approve ? `Approved ${nameOf(v)} v${v.version}. The admin registers it with ${v.channel === "sms" ? "DLT" : "Meta"} next.`
                      : `Sent ${nameOf(v)} v${v.version} back with your note.`)} />} />
              ))}
            </ul>
          )}
        </>
      )}

      {others.length > 0 && (
        <>
          <SectionHead title="Being worked on" count={others.length} />
          <ul className="card-list">
            {others.map((v) => (
              <VersionCard key={v.id} v={v} replaces={active.find((a) => sameSlot(a, v))} actions={isMaker && (
                v.status === "draft" ? (
                  <>
                    <button className="small primary" onClick={() => act(() => api.templateAction(v.id, "submit"),
                      `Sent ${nameOf(v)} v${v.version} to the auditor for review.`)}><Send aria-hidden="true" />Send for review</button>
                    <button className="small" onClick={() => edit(v)}><Pencil aria-hidden="true" />Edit</button>
                    <span className="spacer" />
                    <button className="small danger-outline" onClick={() => act(() => api.templateAction(v.id, "discard"),
                      `Discarded ${nameOf(v)} v${v.version}.`)}><Trash2 aria-hidden="true" />Discard</button>
                  </>
                ) : v.status === "in_review" ? (
                  <>
                    <span className="muted small-text">With the auditor.</span>
                    <span className="spacer" />
                    <button className="small danger-outline" onClick={() => act(() => api.templateAction(v.id, "discard"),
                      `Discarded ${nameOf(v)} v${v.version}.`)}><Trash2 aria-hidden="true" />Withdraw and discard</button>
                  </>
                ) : (
                  <ActivateBox v={v} onActivate={(ref) => act(() => api.activateTemplate(v.id, ref),
                    `${nameOf(v)} v${v.version} is now in use.`)}
                    onDiscard={() => act(() => api.templateAction(v.id, "discard"), `Discarded ${nameOf(v)} v${v.version}.`)} />
                )
              )} />
            ))}
          </ul>
        </>
      )}

      <SectionHead title="In use" count={active.length} />
      {active.length === 0 ? <Empty icon={MessageSquareText} title="No templates in use" /> : (
        <table className="table">
          <thead><tr><th>Template</th><th>Channel</th><th>Language</th><th>For</th><th>Sent by hand by</th><th>Since</th>{isMaker && <th><span className="sr-only">Actions</span></th>}</tr></thead>
          <tbody>
            {active.map((v) => (
              <tr key={v.id}>
                <td><strong>{nameOf(v)}</strong><span className="sub mono">{v.key} v{v.version} · {v.provider_template_id}</span></td>
                <td><ChannelBadge channel={v.channel} /></td>
                <td>{LANGUAGE_NAMES[v.language]}</td>
                <td>{PURPOSE_NAMES[v.purpose] ?? v.purpose}</td>
                <td>{v.send_roles.length ? v.send_roles.map((r) => SENDER_NAMES[r]).join(", ") : <span className="muted">System only</span>}</td>
                <td className="nowrap">{v.activated_at ? dateOf(v.activated_at) : "—"}</td>
                {isMaker && (
                  <td className="actions">
                    {!working.some((w) => sameSlot(w, v)) && !editing && <button className="small" onClick={() => newVersion(v)}><Plus aria-hidden="true" />New version</button>}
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

function ChannelBadge({ channel }: { channel: string }) {
  const Icon = channel === "whatsapp" ? MessageCircle : MessageSquareText;
  return <span className={`badge ${channel === "whatsapp" ? "ok" : ""}`}><Icon aria-hidden="true" />{CHANNEL_NAMES[channel] ?? channel}</span>;
}

// The wording as the patient sees it, with each value the system fills in marked.
function Wording({ text, channel, buttons = [] }: { text: string; channel: string; buttons?: string[] }) {
  return (
    <div className={`message-preview ${channel}`}>
      {text ? text.split(/(\{[a-z0-9_]+\})/g).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))
        : <span className="muted">The wording appears here as you type.</span>}
      {buttons.length > 0 && <div className="buttons">{buttons.map((b) => <span key={b}>{b}</span>)}</div>}
    </div>
  );
}

function VersionCard({ v, replaces, actions }: { v: TemplateVersion; replaces?: TemplateVersion; actions?: ReactNode }) {
  const Icon = v.channel === "whatsapp" ? MessageCircle : MessageSquareText;
  return (
    <li className="card">
      <div className="card-head">
        <span className={`kind-icon ${v.channel === "whatsapp" ? "wa" : ""}`} aria-hidden="true"><Icon /></span>
        <div className="card-title">
          <h3>{nameOf(v)} <span className="code">v{v.version}</span></h3>
          <span className="card-sub"><span className="mono">{v.key}</span> · {CHANNEL_NAMES[v.channel]} · {LANGUAGE_NAMES[v.language]} · {PURPOSE_NAMES[v.purpose] ?? v.purpose}</span>
        </div>
        <span className={`badge ${STATUS[v.status].tone}`}>{STATUS[v.status].label}</span>
      </div>
      <div className="card-body">
        {v.review_note && (
          <p className={v.status === "draft" ? "hint warn" : "hint"}><Info aria-hidden="true" />
            <span><strong>{v.status === "draft" ? "Sent back" : "Reviewer's note"}:</strong> {v.review_note}</span></p>
        )}
        <Wording text={v.body} channel={v.channel} buttons={v.buttons} />
        {replaces && (
          <p className="muted small-text"><strong>Replaces v{replaces.version}, in use now:</strong> {replaces.body}
            {replaces.send_roles.join() !== v.send_roles.join() && ` (sent by hand by ${replaces.send_roles.map((r) => SENDER_NAMES[r]).join(", ") || "no one"})`}</p>
        )}
        <dl className="meta-grid">
          <div><dt>Sent by hand by</dt><dd>{v.send_roles.length ? v.send_roles.map((r) => SENDER_NAMES[r]).join(", ") : "No one (the system sends it)"}</dd></div>
          <div><dt>Written by</dt><dd>{v.drafted_by ?? "—"}</dd></div>
          {v.reviewed_by && <div><dt>{v.status === "draft" ? "Sent back by" : "Approved by"}</dt><dd>{v.reviewed_by}{v.reviewed_at && `, ${dateOf(v.reviewed_at)}`}</dd></div>}
          <div className="wide"><dt>Registered as</dt><dd className="mono">{v.provider_text}</dd></div>
          {v.variables.length > 0 && (
            <div className="wide"><dt>Values</dt><dd>{v.variables.map((x, i) => `${v.channel === "whatsapp" ? `{{${i + 1}}}` : `#${i + 1}`} ${x.name} (up to ${x.max_len})`).join(", ")}</dd></div>
          )}
        </dl>
      </div>
      {actions && <div className="card-foot">{actions}</div>}
    </li>
  );
}

function ReviewBox({ onDecide }: { onDecide: (approve: boolean, note: string, checked: boolean) => void }) {
  const [checked, setChecked] = useState(false);
  const [note, setNote] = useState("");
  return (
    <div className="foot-stack">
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
    </div>
  );
}

function ActivateBox({ v, onActivate, onDiscard }: { v: TemplateVersion; onActivate: (ref: string) => void; onDiscard: () => void }) {
  const [ref, setRef] = useState("");
  const whatsapp = v.channel === "whatsapp";
  return (
    <div className="foot-stack">
      <p className="hint"><Info aria-hidden="true" /><span>
        {whatsapp
          ? "Submit the wording above to Meta in WhatsApp Manager (category Utility). When Meta approves it, enter the template name here."
          : "Register the wording above on your DLT portal under the hospital's header. When it is approved, enter the DLT template ID here."}
        {" "}If the provider rejects it, discard this version and draft a new one.
      </span></p>
      <div className="row-actions">
        <label className="inline">{whatsapp ? "Template name at Meta" : "DLT template ID"}
          <input value={ref} onChange={(e) => setRef(e.target.value)} className="mono"
            placeholder={whatsapp ? `${v.key}_v${v.version}` : "1107…"} />
        </label>
        <button className="small primary" disabled={!ref.trim()} onClick={() => onActivate(ref.trim())}><Power aria-hidden="true" />Turn on</button>
        <span className="spacer" />
        <button className="small danger-outline" onClick={onDiscard}><Trash2 aria-hidden="true" />Discard</button>
      </div>
    </div>
  );
}

function Editor({ catalogue, initial, inUse, onCancel, onSaved }: {
  catalogue: TemplateCatalogue; initial: Editing; inUse?: TemplateVersion; onCancel: () => void;
  onSaved: (v: TemplateVersion) => void;
}) {
  const [form, setForm] = useState(initial);
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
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
    setSaving(true);
    const body = { body: form.body, purpose: system ? null : form.purpose, send_roles: byHand ? form.send_roles : [],
      description: form.description || null };
    try {
      onSaved(form.id ? await api.editTemplate(form.id, body)
        : await api.draftTemplate({ ...body, key: form.key, channel: form.channel, language: form.language }));
    } catch (e) { setError(errorText(e)); } finally { setSaving(false); }
  }

  const title = form.id ? "Edit draft" : form.isNew ? "New template" : "New version";
  return (
    <div className="panel">
      <div className="panel-head">
        <span className="person">
          <h2>{title}</h2>
          {!form.isNew && <span className="code">{form.key} · {CHANNEL_NAMES[form.channel]} · {LANGUAGE_NAMES[form.language]}</span>}
        </span>
        <button className="icon-btn" onClick={onCancel} aria-label="Close"><X aria-hidden="true" /></button>
      </div>
      {error && <Alert>{error}</Alert>}
      <div className="editor">
        <div className="editor-main">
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
          <label>Wording
            <textarea ref={box} rows={5} maxLength={max} value={form.body} onChange={(e) => set({ body: e.target.value })} />
            <span className={`small-text ${form.body.length > max * 0.9 ? "due soon" : "muted"}`}>{form.body.length} of {max} characters</span>
          </label>
          <div className="values" role="group" aria-label="Insert a value">
            <span className="muted small-text">Insert a value:</span>
            {catalogue.variables.filter((v) => allowed.includes(v.name)).map((v) => (
              <button key={v.name} type="button" className="small mono" title={v.description} onClick={() => insert(v.name)}>{`{${v.name}}`}</button>
            ))}
          </div>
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
        </div>
        <aside className="editor-side" aria-label="Preview">
          <span className="preview-label">How it reads</span>
          <Wording text={form.body} channel={form.channel} />
          <p className="hint"><Info aria-hidden="true" /><span>
            No free text: every value is filled in by the system. Use the first name only, and {"{department}"}, which sends a
            sensitive department's public name. Never name a test, result, diagnosis or treatment.
            {form.channel === "whatsapp" && " WhatsApp refuses wording that starts or ends with a value."}
            {form.channel === "sms" && form.purpose === "follow_up_care" && " Follow-up SMS must say how to stop them (for example, call the hospital)."}
          </span></p>
          {inUse && inUse.body === form.body.trim() && (
            <p className="hint warn"><Info aria-hidden="true" /><span>
              This is the wording already in use (v{inUse.version}). Save it only to register it again, for example
              to replace a placeholder DLT ID with the one issued; it still goes to the auditor.
            </span></p>
          )}
        </aside>
      </div>
      <div className="row-actions">
        <button className="primary" disabled={saving || form.body.trim().length < 10 || (form.isNew && form.key.length < 3)} onClick={save}>Save draft</button>
        <button className="secondary" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
