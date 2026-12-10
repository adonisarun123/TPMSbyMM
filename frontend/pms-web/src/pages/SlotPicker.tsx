import { useEffect, useState } from "react";
import { CalendarX2, Check, ChevronLeft, ChevronRight, Moon, Sun, Sunset } from "lucide-react";
import { api, dateOf, Department, Doctor, errorText, Slot, today } from "../api";
import { Alert, Empty } from "../ui";

const PARTS = [
  { label: "Morning", icon: Sun, until: 12 },
  { label: "Afternoon", icon: Sunset, until: 17 },
  { label: "Evening", icon: Moon, until: 24 },
];

const istHour = (iso: string) =>
  Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }).format(new Date(iso)));

function shiftDay(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00`);
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

// Department -> doctor -> day -> slot. Used for new bookings and for rescheduling. Choosing a time only
// selects it; the booking happens on the button below, so a slip of the mouse books nothing.
export default function SlotPicker({ fixedDoctorId, initialDay, actionLabel = "Book", onPick }: {
  fixedDoctorId?: string; initialDay?: string; actionLabel?: string;
  onPick: (doctorId: string, slot: Slot) => Promise<unknown> | void;
}) {
  const [departments, setDepartments] = useState<Department[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [departmentId, setDepartmentId] = useState("");
  const [doctorId, setDoctorId] = useState(fixedDoctorId ?? "");
  const [day, setDay] = useState(initialDay && initialDay > today() ? initialDay : today());
  const [slots, setSlots] = useState<Slot[]>();
  const [chosen, setChosen] = useState<Slot>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (!fixedDoctorId) api.departments().then(setDepartments).catch((e) => setError(errorText(e)));
  }, [fixedDoctorId]);
  useEffect(() => {
    if (departmentId) api.doctors(departmentId).then(setDoctors).catch((e) => setError(errorText(e)));
  }, [departmentId]);
  useEffect(() => {
    setSlots(undefined);
    setChosen(undefined);
    if (doctorId && day) api.slots(doctorId, day).then(setSlots).catch((e) => setError(errorText(e)));
  }, [doctorId, day]);

  async function confirm() {
    if (!chosen) return;
    setSaving(true);
    try { await onPick(doctorId, chosen); } finally { setSaving(false); }
  }

  const groups = PARTS.map((part, i) => ({
    ...part,
    slots: (slots ?? []).filter((s) => {
      const hour = istHour(s.starts_at);
      return hour < part.until && (i === 0 || hour >= PARTS[i - 1].until);
    }),
  })).filter((g) => g.slots.length > 0);

  return (
    <div className="picker">
      {error && <Alert>{error}</Alert>}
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
          <span className="day-nav">
            <button type="button" className="icon-btn" disabled={day <= today()} onClick={() => setDay(shiftDay(day, -1))} aria-label="Previous day">
              <ChevronLeft aria-hidden="true" /></button>
            <input type="date" value={day} min={today()} onChange={(e) => setDay(e.target.value)} />
            <button type="button" className="icon-btn" onClick={() => setDay(shiftDay(day, 1))} aria-label="Next day"><ChevronRight aria-hidden="true" /></button>
          </span>
        </label>
      </div>
      {doctorId && slots && (groups.length === 0 ? (
        <Empty icon={CalendarX2} title="No free times on this day">Try the next day.</Empty>
      ) : groups.map((g) => (
        <div key={g.label} className="slot-group" role="group" aria-label={g.label}>
          <span className="slot-group-head"><g.icon aria-hidden="true" />{g.label}<span className="muted">· {g.slots.length} free</span></span>
          <div className="slot-grid">
            {g.slots.map((s) => {
              const on = chosen?.starts_at === s.starts_at;
              return <button key={s.starts_at} type="button" className={on ? "slot on" : "slot"} aria-pressed={on}
                onClick={() => setChosen(on ? undefined : s)}>{s.local_time}</button>;
            })}
          </div>
        </div>
      )))}
      {doctorId && !slots && !error && <p className="muted">Loading free times…</p>}
      {chosen && (
        <div className="pick-confirm">
          <button type="button" className="primary" disabled={saving} onClick={confirm}>
            <Check aria-hidden="true" />{actionLabel} {chosen.local_time}, {dateOf(chosen.starts_at)}</button>
          <button type="button" className="secondary" onClick={() => setChosen(undefined)}>Choose another time</button>
        </div>
      )}
    </div>
  );
}
