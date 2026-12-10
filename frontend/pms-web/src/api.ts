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
  id: string; patient_id: string; patient_name: string; mrn: string; doctor_id: string | null; doctor_name: string;
  department_name: string; starts_at: string; ends_at: string; status: string; source: string;
  contact_point_id: string; contact_masked: string;
  restricted: boolean; // a sensitive department: doctor and department are hidden
};
export type PatientSummary = {
  id: string; mrn: string; full_name: string; date_of_birth: string | null; phones_masked: string[]; restricted: boolean;
};
export type CallRow = {
  id: string; direction: string; status: string; started_at: string; answered_at: string | null; ended_at: string | null;
  duration_seconds: number | null; phone_masked: string | null; agent_name: string | null; has_recording: boolean;
  recording_expired: boolean;
};
export type Grant = {
  id: string; staff_id: string; staff_name: string; patient_id: string; patient_mrn: string; reason_code: string;
  reason_text: string; granted_at: string; expires_at: string; review_status: string; review_note: string | null;
};
export type PresenceRow = { staff_id: string; name: string; status: string; last_seen: string | null };
export type StaffDetail = {
  id: string; email: string; full_name: string; role: Role; is_active: boolean; phone_masked: string | null;
  department_id: string | null; telephony_agent_id: string | null; last_sign_in: string | null;
};
export type DepartmentAdmin = { id: string; name: string; public_name: string; is_sensitive: boolean; is_bookable_online: boolean };
export type DoctorAdmin = { id: string; full_name: string; department_id: string; is_active: boolean };
export type ScheduleBlock = { weekday: number; start_time: string; end_time: string; slot_minutes: number };
export type ConsentRow = { channel: string; purpose: string; action: string };
export type Contact = {
  contact_point_id: string; phone_masked: string; relation: string; is_primary: boolean; verified: boolean;
  consents: ConsentRow[];
};
export type PatientDetail = {
  id: string; mrn: string; full_name: string; date_of_birth: string | null; sex: string;
  preferred_language: string; contacts: Contact[];
  access_seconds_left: number | null; // set when the record was opened with break-glass access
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
  grant_id: string | null; // set when the action happened under a break-glass grant
  actor_name: string | null;
};
export type StaffMember = { id: string; email: string; full_name: string; role: Role; is_active: boolean };
export type DataRequestKind = "access" | "correction" | "erasure" | "grievance";
export type Report = {
  from: string; to: string;
  calls: {
    offered: number; answered: number; abandoned: number; answer_rate: number | null; abandon_rate: number | null;
    answered_within_target: number; service_level: number | null; target_seconds: number; target_rate: number;
    average_wait_seconds: number | null; outbound: number; outbound_connected: number;
  };
  callbacks: {
    created: number; closed: number; closed_within_target: number; within_target_rate: number | null;
    target_hours: number; median_hours_to_close: number | null; open_now: number;
  };
  messages: {
    template: string; channel: string; sent: number; delivered: number; read: number; failed: number;
    delivery_rate: number | null; read_rate: number | null; failure_rate: number | null;
  }[];
  appointments: { total: number; by_source: Record<string, number>; by_status: Record<string, number>; no_show_rate: number | null };
  daily: { day: string; inbound: number; answered: number; abandoned: number }[];
};
export type DataRequestRow = {
  id: string; reference: string; kind: DataRequestKind; status: string; channel: string; details: string;
  received_at: string; due_at: string; overdue: boolean; patient_id: string | null; patient_mrn: string | null;
  relation: string | null; phone_masked: string; raised_by: string | null; handled_by: string | null;
  resolution: string | null; resolved_at: string | null;
};

export type TemplateStatus = "draft" | "in_review" | "approved" | "active" | "retired" | "discarded";
export type TemplateVersion = {
  id: string; key: string; channel: "whatsapp" | "sms"; language: "en" | "hi"; version: number; status: TemplateStatus;
  description: string | null; body: string; provider_text: string;
  variables: { name: string; type: string; max_len: number }[]; buttons: string[]; purpose: string; category: string;
  send_roles: Role[]; is_system: boolean; provider_template_id: string | null; drafted_by: string | null;
  submitted_at: string | null; reviewed_by: string | null; reviewed_at: string | null; review_note: string | null;
  activated_at: string | null; retired_at: string | null; created_at: string;
};
export type TemplateCatalogue = {
  variables: { name: string; type: string; max_len: number; description: string }[];
  contexts: Record<string, string[]>;
  system_templates: Record<string, { context: string; purpose: string }>;
  not_sent_by_hand: string[]; send_roles: Role[]; max_body: Record<string, number>;
};
export type TemplateDraft = {
  key?: string; channel?: string; language?: string; body: string; purpose?: string | null; send_roles: Role[];
  description?: string | null;
};
export type SendOptions = {
  language: string;
  contacts: { contact_point_id: string; phone_masked: string; relation: string; consented: Record<string, string[]> }[];
  templates: { key: string; description: string | null; purpose: string; channels: string[]; needs_appointment: boolean }[];
  appointments: { id: string; starts_at: string; status: string; doctor_name: string; department_name: string }[];
};
export type SendRequest = {
  patient_id: string; contact_point_id: string; template_key: string; channels: string[]; appointment_id?: string | null;
};
export type DelayDoctor = {
  doctor_id: string; doctor_name: string; department_name: string;
  sessions: {
    // off_schedule: appointments outside today's schedule, grouped; start is still what identifies it
    start: string; end: string; off_schedule: boolean; waiting: number; reachable: number;
    last_notice: { at: string; delay_minutes: number; sent: number } | null;
  }[];
};
export type DelaySent = {
  recipients: number; sent: number; failed: number; not_reached: number; not_reached_times: string[]; failed_times: string[];
};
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
  correctPatient: (id: string, body: Record<string, string>) =>
    call<void>(`/api/patients/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  logDataRequest: (patientId: string, body: { kind: DataRequestKind; contact_point_id: string; details: string }) =>
    post<DataRequestRow>(`/api/patients/${patientId}/data-requests`, body),
  reports: (from: string, to: string) => call<Report>(`/api/reports?from=${from}&to=${to}`),
  dataRequests: (state: "open" | "closed") => call<DataRequestRow[]>(`/api/data-requests?state=${state}`),
  decideDataRequest: (id: string, status: "in_progress" | "done" | "rejected", resolution?: string) =>
    post<DataRequestRow>(`/api/data-requests/${id}/decision`, { status, resolution }),
  recordConsent: (patientId: string, body: unknown) => post<ConsentRow[]>(`/api/patients/${patientId}/consents`, body),
  callTasks: () => call<CallTask[]>("/api/call-tasks"),
  closeCallTask: (id: string) => post<void>(`/api/call-tasks/${id}/close`),
  inbox: () => call<InboxItem[]>("/api/inbox"),
  reply: (id: string, text: string) => post<void>(`/api/inbox/${id}/reply`, { text }),
  inboxDone: (id: string) => post<void>(`/api/inbox/${id}/done`),
  followUp: (id: string) => post<void>(`/api/inbox/${id}/follow-up`),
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
  recordOutcome: (id: string, outcome: "attended" | "no_show") =>
    post<Appointment>(`/api/appointments/${id}/outcome`, { outcome }),
  mergePatient: (id: string, intoId: string) => post<PatientSummary>(`/api/patients/${id}/merge`, { into_patient_id: intoId }),
  adminStaff: () => call<StaffDetail[]>("/api/admin/staff"),
  createStaff: (body: unknown) => post<StaffDetail>("/api/admin/staff", body),
  updateStaff: (id: string, body: unknown) => post<StaffDetail>(`/api/admin/staff/${id}`, body),
  setStaffActive: (id: string, active: boolean) => post<StaffDetail>(`/api/admin/staff/${id}/${active ? "enable" : "disable"}`),
  resetMfa: (id: string) => post<void>(`/api/admin/staff/${id}/reset-mfa`),
  adminDepartments: () => call<DepartmentAdmin[]>("/api/admin/departments"),
  saveDepartment: (id: string | null, body: unknown) =>
    post<DepartmentAdmin>(id ? `/api/admin/departments/${id}` : "/api/admin/departments", body),
  adminDoctors: () => call<DoctorAdmin[]>("/api/admin/doctors"),
  saveDoctor: (id: string | null, body: unknown) => post<DoctorAdmin>(id ? `/api/admin/doctors/${id}` : "/api/admin/doctors", body),
  schedule: (doctorId: string) => call<ScheduleBlock[]>(`/api/admin/doctors/${doctorId}/schedule`),
  saveSchedule: (doctorId: string, blocks: ScheduleBlock[]) =>
    call<ScheduleBlock[]>(`/api/admin/doctors/${doctorId}/schedule`, { method: "PUT", body: JSON.stringify(blocks) }),
  templates: () => call<TemplateVersion[]>("/api/message-templates"),
  templateCatalogue: () => call<TemplateCatalogue>("/api/message-templates/catalogue"),
  draftTemplate: (body: TemplateDraft) => post<TemplateVersion>("/api/message-templates", body),
  editTemplate: (id: string, body: TemplateDraft) =>
    call<TemplateVersion>(`/api/message-templates/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  templateAction: (id: string, action: "submit" | "discard" | "retire") =>
    post<TemplateVersion>(`/api/message-templates/${id}/${action}`),
  reviewTemplate: (id: string, body: { approve: boolean; note?: string; checked_for_health_information?: boolean }) =>
    post<TemplateVersion>(`/api/message-templates/${id}/review`, body),
  activateTemplate: (id: string, providerTemplateId: string) =>
    post<TemplateVersion>(`/api/message-templates/${id}/activate`, { provider_template_id: providerTemplateId }),
  sendOptions: (patientId: string) => call<SendOptions>(`/api/notifications/options?patient_id=${patientId}`),
  previewMessage: (body: SendRequest) => post<{ channel: string; language: string; text: string }[]>("/api/notifications/preview", body),
  sendMessage: (body: SendRequest) => post<{ channel: string; status: string; error_code: string | null }[]>("/api/notifications/send", body),
  delayOverview: () => call<DelayDoctor[]>("/api/notifications/delay"),
  sendDelay: (doctorId: string, sessionStart: string, delayMinutes: number) =>
    post<DelaySent>("/api/notifications/bulk-delay", { doctor_id: doctorId, session_start: sessionStart, delay_minutes: delayMinutes }),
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
