import { useEffect, useState } from "react";
import { api, Department, Doctor, errorText, Slot, today } from "../api";

// Department -> doctor -> day -> slot. Used for new bookings and for rescheduling.
export default function SlotPicker({ fixedDoctorId, onPick }: { fixedDoctorId?: string; onPick: (doctorId: string, slot: Slot) => void }) {
  const [departments, setDepartments] = useState<Department[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [departmentId, setDepartmentId] = useState("");
  const [doctorId, setDoctorId] = useState(fixedDoctorId ?? "");
  const [day, setDay] = useState(today());
  const [slots, setSlots] = useState<Slot[]>([]);
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (!fixedDoctorId) api.departments().then(setDepartments).catch((e) => setError(errorText(e)));
  }, [fixedDoctorId]);
  useEffect(() => {
    if (departmentId) api.doctors(departmentId).then(setDoctors).catch((e) => setError(errorText(e)));
  }, [departmentId]);
  useEffect(() => {
    setSlots([]);
    if (doctorId && day) api.slots(doctorId, day).then(setSlots).catch((e) => setError(errorText(e)));
  }, [doctorId, day]);

  return (
    <div className="picker">
      {error && <p className="error">{error}</p>}
      <div className="fields">
        {!fixedDoctorId && (
          <>
            <label>Department
              <select value={departmentId} onChange={(e) => { setDepartmentId(e.target.value); setDoctorId(""); }}>
                <option value="">Choose…</option>
                {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select>
            </label>
            <label>Doctor
              <select value={doctorId} disabled={!departmentId} onChange={(e) => setDoctorId(e.target.value)}>
                <option value="">Choose…</option>
                {doctors.map((d) => <option key={d.id} value={d.id}>{d.full_name}</option>)}
              </select>
            </label>
          </>
        )}
        <label>Day
          <input type="date" value={day} min={today()} onChange={(e) => setDay(e.target.value)} />
        </label>
      </div>
      {doctorId && (slots.length === 0 ? <p className="muted">No free times on this day.</p> : (
        <div className="slot-grid">
          {slots.map((s) => <button key={s.starts_at} className="slot" onClick={() => onPick(doctorId, s)}>{s.local_time}</button>)}
        </div>
      ))}
    </div>
  );
}
