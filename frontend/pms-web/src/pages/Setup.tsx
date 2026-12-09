import { useCallback, useEffect, useRef, useState } from "react";
import { Building2, Clock, Plus, Stethoscope, Trash2, X } from "lucide-react";
import { api, DepartmentAdmin, DoctorAdmin, errorText, ScheduleBlock } from "../api";
import { initials } from "../people";
import { Alert, PageHead, SectionHead, Stats } from "../ui";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export default function Setup() {
  const [departments, setDepartments] = useState<DepartmentAdmin[]>([]);
  const [doctors, setDoctors] = useState<DoctorAdmin[]>([]);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [hoursFor, setHoursFor] = useState<DoctorAdmin>();

  const load = useCallback(() => {
    Promise.all([api.adminDepartments(), api.adminDoctors()])
      .then(([d, doc]) => { setDepartments(d); setDoctors(doc); })
      .catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>, done: string) {
    setError(undefined);
    setNotice(undefined);
    try { await action(); setNotice(done); load(); } catch (e) { setError(errorText(e)); }
  }

  return (
    <section>
      <PageHead title="Departments and doctors"
        description="What patients can book, and when. Changes apply to new bookings; existing appointments stay as they are." />
      <Stats label="Set-up at a glance" items={[
        { label: "Departments", value: departments.length },
        { label: "Booked online", value: departments.filter((d) => d.is_bookable_online).length, tone: "info" },
        { label: "Sensitive", value: departments.filter((d) => d.is_sensitive).length, tone: "warn" },
        { label: "Active doctors", value: doctors.filter((d) => d.is_active).length, tone: "ok" },
      ]} />
      {error && <Alert>{error}</Alert>}
      {notice && <Alert tone="ok">{notice}</Alert>}

      <SectionHead title="Departments" count={departments.length} />
      <p className="muted">
        Patients see the public name in messages. A sensitive department needs a neutral public name, and its patients'
        records are restricted to that department's doctors.
      </p>
      <table className="table edit-table">
        <thead><tr><th>Name</th><th>Public name</th><th>Sensitive</th><th>Online booking</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {departments.map((d) => <DepartmentRow key={d.id} dept={d} onSave={(body) => act(() => api.saveDepartment(d.id, body), `${body.name} saved.`)} />)}
          <DepartmentRow key={`new-${departments.length}`} dept={null} onSave={(body) => act(() => api.saveDepartment(null, body), `${body.name} added.`)} />
        </tbody>
      </table>

      <SectionHead title="Doctors" count={doctors.length} />
      <p className="muted">Inactive doctors can't be booked. Set each doctor's weekly hours to open their appointment times.</p>
      <table className="table edit-table">
        <thead><tr><th>Name</th><th>Department</th><th>Bookable</th><th><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {doctors.map((d) => (
            <DoctorRow key={d.id} doctor={d} departments={departments} onHours={() => setHoursFor(d)}
              onSave={(body) => act(() => api.saveDoctor(d.id, body), `${body.full_name} saved.`)} />
          ))}
          <DoctorRow key={`new-${doctors.length}`} doctor={null} departments={departments}
            onSave={(body) => act(() => api.saveDoctor(null, body), `${body.full_name} added. Now set their hours.`)} />
        </tbody>
      </table>

      {hoursFor && <Hours key={hoursFor.id} doctor={hoursFor} onClose={() => setHoursFor(undefined)}
        onSaved={() => { setHoursFor(undefined); setNotice(`Hours saved for ${hoursFor.full_name}. Existing appointments are unchanged.`); }} />}
    </section>
  );
}

function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <label className="switch">
      <input type="checkbox" role="switch" aria-label={label} checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="track" aria-hidden="true" />
      <span className="switch-text" aria-hidden="true">{checked ? "Yes" : "No"}</span>
    </label>
  );
}

type DeptBody = { name: string; public_name: string; is_sensitive: boolean; is_bookable_online: boolean };

function DepartmentRow({ dept, onSave }: { dept: DepartmentAdmin | null; onSave: (body: DeptBody) => void }) {
  const initial: DeptBody = {
    name: dept?.name ?? "", public_name: dept?.public_name ?? "", is_sensitive: dept?.is_sensitive ?? false,
    is_bookable_online: dept?.is_bookable_online ?? true,
  };
  const [form, setForm] = useState<DeptBody>(initial);
  const changed = (Object.keys(initial) as (keyof DeptBody)[]).some((k) => form[k] !== initial[k]);
  const label = dept?.name || "the new department";
  return (
    <tr className={dept ? undefined : "new-row"}>
      <td>
        <span className="person">
          <span className="kind-icon" aria-hidden="true">{dept ? <Building2 /> : <Plus />}</span>
          <input aria-label={dept ? `Name of ${dept.name}` : "New department name"} placeholder={dept ? "" : "Add a department"}
            value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </span>
      </td>
      <td><input aria-label={`Public name of ${label}`} value={form.public_name} placeholder={dept ? "" : "Shown to patients"}
        onChange={(e) => setForm({ ...form, public_name: e.target.value })} /></td>
      <td><Switch label={`${label} is sensitive`} checked={form.is_sensitive} onChange={(v) => setForm({ ...form, is_sensitive: v })} /></td>
      <td><Switch label={`${label} can be booked online`} checked={form.is_bookable_online} onChange={(v) => setForm({ ...form, is_bookable_online: v })} /></td>
      <td className="actions">
        {dept && changed && <span className="unsaved">Unsaved</span>}
        <button className={dept && changed ? "small primary" : "small"} disabled={!changed || form.name.trim().length < 2} onClick={() => onSave(form)}>
          {dept ? "Save" : <><Plus aria-hidden="true" />Add</>}</button>
      </td>
    </tr>
  );
}

type DoctorBody = { full_name: string; department_id: string; is_active: boolean };

function DoctorRow({ doctor, departments, onSave, onHours }: {
  doctor: DoctorAdmin | null; departments: DepartmentAdmin[]; onSave: (body: DoctorBody) => void; onHours?: () => void;
}) {
  const initial: DoctorBody = {
    full_name: doctor?.full_name ?? "", department_id: doctor?.department_id ?? departments[0]?.id ?? "",
    is_active: doctor?.is_active ?? true,
  };
  const [form, setForm] = useState<DoctorBody>(initial);
  // The new-doctor row is created before departments load; pick the first one once they arrive.
  useEffect(() => {
    if (!doctor && !form.department_id && departments[0]) setForm((f) => ({ ...f, department_id: departments[0].id }));
  }, [doctor, departments, form.department_id]);
  const changed = doctor
    ? form.full_name !== initial.full_name || form.department_id !== initial.department_id || form.is_active !== initial.is_active
    : form.full_name.trim().length > 0;
  const label = doctor?.full_name || "the new doctor";
  return (
    <tr className={doctor ? undefined : "new-row"}>
      <td>
        <span className="person">
          {doctor ? <span className="avatar sm" aria-hidden="true">{initials(doctor.full_name)}</span>
            : <span className="kind-icon" aria-hidden="true"><Plus /></span>}
          <input aria-label={doctor ? `Name of ${doctor.full_name}` : "New doctor's name"} placeholder={doctor ? "" : "Add a doctor, e.g. Dr. Asha Rao"}
            value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
        </span>
      </td>
      <td>
        <select aria-label={`Department of ${label}`} value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
          {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </td>
      <td><Switch label={`${label} can be booked`} checked={form.is_active} onChange={(v) => setForm({ ...form, is_active: v })} /></td>
      <td className="actions">
        {doctor && changed && <span className="unsaved">Unsaved</span>}
        {onHours && <button className="small" onClick={onHours}><Clock aria-hidden="true" />Hours</button>}
        <button className={doctor && changed ? "small primary" : "small"} disabled={!changed || form.full_name.trim().length < 2 || !form.department_id}
          onClick={() => onSave(form)}>{doctor ? "Save" : <><Plus aria-hidden="true" />Add</>}</button>
      </td>
    </tr>
  );
}

function Hours({ doctor, onClose, onSaved }: { doctor: DoctorAdmin; onClose: () => void; onSaved: () => void }) {
  const [blocks, setBlocks] = useState<ScheduleBlock[]>();
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    api.schedule(doctor.id).then((b) => setBlocks(b.map((x) => ({ ...x, start_time: x.start_time.slice(0, 5), end_time: x.end_time.slice(0, 5) }))))
      .catch((e) => setError(errorText(e)));
  }, [doctor.id]);
  const loaded = blocks !== undefined;
  useEffect(() => {
    if (!loaded) return; // scroll once the rows are in, so the whole panel fits
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    panel.current?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
  }, [loaded]);
  const list = blocks ?? [];
  const update = (i: number, patch: Partial<ScheduleBlock>) => setBlocks(list.map((b, j) => (j === i ? { ...b, ...patch } : b)));

  async function save() {
    setError(undefined);
    setSaving(true);
    try { await api.saveSchedule(doctor.id, list); onSaved(); } catch (e) { setError(errorText(e)); } finally { setSaving(false); }
  }

  return (
    <div className="panel scroll-target" ref={panel}>
      <div className="panel-head">
        <span className="person">
          <span className="kind-icon" aria-hidden="true"><Stethoscope /></span>
          <span><h2>Weekly hours</h2><span className="sub muted small-text">{doctor.full_name}</span></span>
        </span>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X aria-hidden="true" /></button>
      </div>
      <p className="muted">Each block offers appointments of the given length. A doctor can have more than one block a day.</p>
      {error && <Alert>{error}</Alert>}
      {blocks && list.length === 0 ? (
        <p className="hint warn"><Clock aria-hidden="true" /><span>No hours yet, so this doctor can't be booked. Add a block to start.</span></p>
      ) : list.length > 0 && (
        <table className="table dense edit-table">
          <thead><tr><th>Day</th><th>From</th><th>To</th><th>Minutes per slot</th><th><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>
            {list.map((b, i) => (
              <tr key={i}>
                <td>
                  <select aria-label={`Day of block ${i + 1}`} value={b.weekday} onChange={(e) => update(i, { weekday: Number(e.target.value) })}>
                    {DAYS.map((d, n) => <option key={d} value={n}>{d}</option>)}
                  </select>
                </td>
                <td><input type="time" aria-label={`Start of block ${i + 1}`} value={b.start_time} onChange={(e) => update(i, { start_time: e.target.value })} /></td>
                <td><input type="time" aria-label={`End of block ${i + 1}`} value={b.end_time} onChange={(e) => update(i, { end_time: e.target.value })} /></td>
                <td><input type="number" aria-label={`Minutes per slot in block ${i + 1}`} min={5} max={120} value={b.slot_minutes} onChange={(e) => update(i, { slot_minutes: Number(e.target.value) })} /></td>
                <td className="actions">
                  <button className="icon-btn remove" aria-label={`Remove block ${i + 1}`} onClick={() => setBlocks(list.filter((_, j) => j !== i))}><Trash2 aria-hidden="true" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row-actions">
        <button className="secondary" onClick={() => setBlocks([...list, { weekday: 0, start_time: "09:30", end_time: "13:30", slot_minutes: 15 }])}>
          <Plus aria-hidden="true" />Add block</button>
        <button className="primary" disabled={!blocks || saving} onClick={save}>Save hours</button>
        <button className="secondary" onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}
