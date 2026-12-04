import { getToken, setToken } from "./auth";

const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check the network and try again.");
  }
  if (response.status === 401) setToken(null);
  const text = await response.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!response.ok) {
    throw new ApiError(response.status, data?.error?.message ?? "Something went wrong.", data?.error?.code);
  }
  return data as T;
}

const post = <T>(path: string, body?: unknown) =>
  call<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export type Role = "ADMIN" | "SUPERVISOR" | "AGENT" | "FRONT_DESK" | "DOCTOR" | "AUDITOR";
export type Me = { id: string; email: string; full_name: string; role: Role; branch_id: string | null };
export type Department = { id: string; name: string };
export type Doctor = { id: string; full_name: string; department_id: string };
export type Slot = { starts_at: string; local_time: string };
export type Appointment = {
  id: string; patient_id: string; patient_name: string; mrn: string; doctor_id: string; doctor_name: string;
  department_name: string; starts_at: string; ends_at: string; status: string; source: string;
  contact_point_id: string; contact_masked: string;
};
export type PatientSummary = {
  id: string; mrn: string; full_name: string; date_of_birth: string | null; phones_masked: string[]; restricted: boolean;
};
export type CallRow = {
  id: string; direction: string; status: string; started_at: string; answered_at: string | null; ended_at: string | null;
  duration_seconds: number | null; phone_masked: string | null; agent_name: string | null; has_recording: boolean;
};
export type Grant = {
  id: string; staff_id: string; staff_name: string; patient_id: string; patient_mrn: string; reason_code: string;
  reason_text: string; granted_at: string; expires_at: string; review_status: string; review_note: string | null;
};
export type PresenceRow = { staff_id: string; name: string; status: string; last_seen: string | null };
export type ConsentRow = { channel: string; purpose: string; action: string };
export type Contact = {
  contact_point_id: string; phone_masked: string; relation: string; is_primary: boolean; verified: boolean;
  consents: ConsentRow[];
};
export type PatientDetail = {
  id: string; mrn: string; full_name: string; date_of_birth: string | null; sex: string;
  preferred_language: string; contacts: Contact[];
};
export type TimelineItem = { at: string; kind: string; summary: string; details: Record<string, unknown> };
export type CallTask = {
  id: string; reason: string; status: string; created_at: string; patient_id: string; patient_name: string;
  mrn: string; appointment: Appointment | null;
};
export type InboxItem = {
  message_id: string; received_at: string; text: string | null; button_payload: string | null; phone_masked: string;
  patient_id: string | null; patient_name: string | null; appointment_id: string | null; reply_window_open: boolean;
};
export type AuditEntry = {
  id: number; occurred_at: string; actor_type: string; actor_id: string | null; action: string;
  entity_type: string | null; entity_id: string | null; patient_id: string | null; ip: string | null;
  details: Record<string, unknown>;
};
export type StaffMember = { id: string; email: string; full_name: string; role: Role; is_active: boolean };

export const api = {
  devStaff: () => call<StaffMember[]>("/dev/staff"),
  devLogin: (staffId: string) => post<{ access_token: string }>("/dev/login", { staff_id: staffId }),
  me: () => call<Me>("/api/me"),
  departments: () => call<Department[]>("/api/departments"),
  doctors: (departmentId?: string) => call<Doctor[]>(`/api/doctors${departmentId ? `?department_id=${departmentId}` : ""}`),
  slots: (doctorId: string, day: string) => call<Slot[]>(`/api/slots?doctor_id=${doctorId}&day=${day}`),
  appointments: (day: string, doctorId?: string) =>
    call<Appointment[]>(`/api/appointments?day=${day}${doctorId ? `&doctor_id=${doctorId}` : ""}`),
  book: (body: { patient_id: string; contact_point_id: string; doctor_id: string; starts_at: string }) =>
    post<Appointment>("/api/appointments", body),
  confirm: (id: string) => post<Appointment>(`/api/appointments/${id}/confirm`),
  cancel: (id: string, reason: string) => post<Appointment>(`/api/appointments/${id}/cancel`, { reason }),
  reschedule: (id: string, startsAt: string) => post<Appointment>(`/api/appointments/${id}/reschedule`, { starts_at: startsAt }),
  searchPatients: (q: string) => call<PatientSummary[]>(`/api/patients?q=${encodeURIComponent(q)}`),
  createPatient: (body: unknown) => post<PatientSummary>("/api/patients", body),
  patient: (id: string) => call<PatientDetail>(`/api/patients/${id}`),
  timeline: (id: string) => call<TimelineItem[]>(`/api/patients/${id}/timeline`),
  recordConsent: (patientId: string, body: unknown) => post<ConsentRow[]>(`/api/patients/${patientId}/consents`, body),
  callTasks: () => call<CallTask[]>("/api/call-tasks"),
  closeCallTask: (id: string) => post<void>(`/api/call-tasks/${id}/close`),
  inbox: () => call<InboxItem[]>("/api/inbox"),
  reply: (id: string, text: string) => post<void>(`/api/inbox/${id}/reply`, { text }),
  inboxDone: (id: string) => post<void>(`/api/inbox/${id}/done`),
  audit: (params: Record<string, string>) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString();
    return call<AuditEntry[]>(`/api/audit${query ? `?${query}` : ""}`);
  },
  staff: () => call<StaffMember[]>("/api/staff"),
  startCall: (patientId: string, contactPointId: string) =>
    post<CallRow>("/api/calls", { patient_id: patientId, contact_point_id: contactPointId }),
  patientCalls: (patientId: string) => call<CallRow[]>(`/api/patients/${patientId}/calls`),
  playRecording: (callId: string) => post<{ url: string; expires_in_seconds: number }>(`/api/calls/${callId}/recording`),
  breakGlass: (patientId: string, reasonCode: string, reasonText: string) =>
    post<Grant>(`/api/patients/${patientId}/break-glass`, { reason_code: reasonCode, reason_text: reasonText }),
  grants: (status = "pending") => call<Grant[]>(`/api/break-glass?status=${status}`),
  reviewGrant: (id: string, outcome: "justified" | "not_justified", note: string) =>
    post<Grant>(`/api/break-glass/${id}/review`, { outcome, note }),
  presence: () => call<PresenceRow[]>("/api/presence"),
};

export const API_BASE = BASE;

export function errorText(error: unknown): string {
  return error instanceof ApiError || error instanceof Error ? error.message : "Something went wrong.";
}

export const today = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
export const timeOf = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" });
export const dateOf = (iso: string) =>
  new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });
export const dateTimeOf = (iso: string) => `${dateOf(iso)}, ${timeOf(iso)}`;
