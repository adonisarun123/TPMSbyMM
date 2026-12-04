import { useCallback, useEffect, useState } from "react";
import { api, DepartmentAdmin, DoctorAdmin, errorText, ScheduleBlock } from "../api";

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
      <header className="page-head"><h1>Departments and doctors</h1></header>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="ok" role="status">{notice}</p>}

      <h2>Departments</h2>
      <p className="muted">Patients see the public name in messages. Sensitive departments need a neutral public name, and their patients' records are restricted to that department's doctors.</p>
      <table className="table">
        <thead><tr><th>Name</th><th>Public name</th><th>Sensitive</th><th>Online booking</th><th /></tr></thead>
        <tbody>
          {departments.map((d) => <DepartmentRow key={d.id} dept={d} onSave={(body) => act(() => api.saveDepartment(d.id, body), `${body.name} saved.`)} />)}
          <DepartmentRow key={`new-${departments.length}`} dept={null} onSave={(body) => act(() => api.saveDepartment(null, body), `${body.name} added.`)} />
        </tbody>
      </table>

      <h2>Doctors</h2>
      <table className="table">
        <thead><tr><th>Name</th><th>Department</th><th>Active</th><th /></tr></thead>
        <tbody>
          {doctors.map((d) => (
            <DoctorRow key={d.id} doctor={d} departments={departments} onHours={() => setHoursFor(d)}
              onSave={(body) => act(() => api.saveDoctor(d.id, body), `${body.full_name} saved.`)} />
          ))}
          <DoctorRow key={`new-${doctors.length}`} doctor={null} departments={departments}
            onSave={(body) => act(() => api.saveDoctor(null, body), `${body.full_name} added. Now set their hours.`)} />
        </tbody>
      </table>

      {hoursFor && <Hours doctor={hoursFor} onClose={() => setHoursFor(undefined)}
        onSaved={() => { setHoursFor(undefined); setNotice(`Hours saved for ${hoursFor.full_name}. Existing appointments are unchanged.`); }} />}
    </section>
  );
}

type DeptBody = { name: string; public_name: string; is_sensitive: boolean; is_bookable_online: boolean };

function DepartmentRow({ dept, onSave }: { dept: DepartmentAdmin | null; onSave: (body: DeptBody) => void }) {
  const [form, setForm] = useState<DeptBody>({
    name: dept?.name ?? "", public_name: dept?.public_name ?? "", is_sensitive: dept?.is_sensitive ?? false,
    is_bookable_online: dept?.is_bookable_online ?? true,
  });
  return (
    <tr>
      <td><input aria-label="Name" placeholder={dept ? "" : "New department"} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></td>
      <td><input aria-label="Public name" value={form.public_name} onChange={(e) => setForm({ ...form, public_name: e.target.value })} /></td>
      <td><input type="checkbox" aria-label="Sensitive" checked={form.is_sensitive} onChange={(e) => setForm({ ...form, is_sensitive: e.target.checked })} /></td>
      <td><input type="checkbox" aria-label="Online booking" checked={form.is_bookable_online} onChange={(e) => setForm({ ...form, is_bookable_online: e.target.checked })} /></td>
      <td className="actions"><button className="small" disabled={form.name.trim().length < 2} onClick={() => onSave(form)}>{dept ? "Save" : "Add"}</button></td>
    </tr>
  );
}

type DoctorBody = { full_name: string; department_id: string; is_active: boolean };

function DoctorRow({ doctor, departments, onSave, onHours }: {
  doctor: DoctorAdmin | null; departments: DepartmentAdmin[]; onSave: (body: DoctorBody) => void; onHours?: () => void;
}) {
  const [form, setForm] = useState<DoctorBody>({
    full_name: doctor?.full_name ?? "", department_id: doctor?.department_id ?? departments[0]?.id ?? "",
    is_active: doctor?.is_active ?? true,
  });
  return (
    <tr>
      <td><input aria-label="Doctor's name" placeholder={doctor ? "" : "New doctor"} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></td>
      <td>
        <select aria-label="Department" value={form.department_id} onChange={(e) => setForm({ ...form, department_id: e.target.value })}>
          {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </td>
      <td><input type="checkbox" aria-label="Active" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} /></td>
      <td className="actions">
        <button className="small" disabled={form.full_name.trim().length < 2 || !form.department_id} onClick={() => onSave(form)}>{doctor ? "Save" : "Add"}</button>
        {onHours && <button className="small" onClick={onHours}>Hours</button>}
      </td>
    </tr>
  );
}

function Hours({ doctor, onClose, onSaved }: { doctor: DoctorAdmin; onClose: () => void; onSaved: () => void }) {
  const [blocks, setBlocks] = useState<ScheduleBlock[]>([]);
  const [error, setError] = useState<string>();
  useEffect(() => {
    api.schedule(doctor.id).then((b) => setBlocks(b.map((x) => ({ ...x, start_time: x.start_time.slice(0, 5), end_time: x.end_time.slice(0, 5) }))))
      .catch((e) => setError(errorText(e)));
  }, [doctor.id]);
  const update = (i: number, patch: Partial<ScheduleBlock>) => setBlocks(blocks.map((b, j) => (j === i ? { ...b, ...patch } : b)));

  return (
    <div className="panel">
      <h2>Weekly hours: {doctor.full_name}</h2>
      <p className="muted">Each block offers appointments of the given length. Changing hours doesn't move existing appointments.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <table className="table dense">
        <thead><tr><th>Day</th><th>From</th><th>To</th><th>Minutes per slot</th><th /></tr></thead>
        <tbody>
          {blocks.map((b, i) => (
            <tr key={i}>
              <td>
                <select aria-label="Day" value={b.weekday} onChange={(e) => update(i, { weekday: Number(e.target.value) })}>
                  {DAYS.map((d, n) => <option key={d} value={n}>{d}</option>)}
                </select>
              </td>
              <td><input type="time" aria-label="From" value={b.start_time} onChange={(e) => update(i, { start_time: e.target.value })} /></td>
              <td><input type="time" aria-label="To" value={b.end_time} onChange={(e) => update(i, { end_time: e.target.value })} /></td>
              <td><input type="number" aria-label="Minutes per slot" min={5} max={120} value={b.slot_minutes} onChange={(e) => update(i, { slot_minutes: Number(e.target.value) })} /></td>
              <td><button className="small" onClick={() => setBlocks(blocks.filter((_, j) => j !== i))}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row-actions">
        <button className="secondary" onClick={() => setBlocks([...blocks, { weekday: 0, start_time: "09:30", end_time: "13:30", slot_minutes: 15 }])}>Add block</button>
        <button className="primary" onClick={async () => {
          setError(undefined);
          try { await api.saveSchedule(doctor.id, blocks); onSaved(); } catch (e) { setError(errorText(e)); }
        }}>Save hours</button>
        <button className="link" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
