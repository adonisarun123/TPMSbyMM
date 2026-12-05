const BASE = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, { ...init, headers: { ...headers, ...(init.headers ?? {}) } });
  } catch {
    throw new ApiError(0, "We couldn't reach the hospital. Check your connection and try again.");
  }
  const text = await response.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!response.ok) {
    const message = data?.error?.message ?? (response.status === 422 ? "Some details are missing or invalid." : "Something went wrong. Please try again.");
    throw new ApiError(response.status, message, data?.error?.code);
  }
  return data as T;
}

export type Department = { id: string; name: string };
export type Doctor = { id: string; full_name: string; department_id: string };
export type Slot = { starts_at: string; local_time: string };
export type Appointment = {
  id: string;
  reference: string;
  starts_at: string;
  ends_at: string;
  status: string;
  doctor_name: string;
  department_name: string;
  patient_first_name: string;
};
export type ConsentState = { channel: string; purpose: string; action: string };
export type DataRequestKind = "access" | "correction" | "erasure" | "grievance";
export type DataRequest = {
  id: string; reference: string; kind: DataRequestKind; status: string; patient_name: string | null;
  received_at: string; due_at: string; resolution: string | null; resolved_at: string | null;
  data_available_until: string | null;
};
export type PhonePatient = { id: string; full_name: string };
export type MyData = {
  generated_at: string; hospital: string;
  patient: { mrn: string; full_name: string; date_of_birth: string | null; sex: string; preferred_language: string };
  phones: string[];
  appointments: { starts_at: string; doctor: string; department: string; status: string; booked_via: string }[];
  consent_history: { at: string; phone: string; channel: string; purpose: string; action: string; source: string }[];
  messages: { at: string; direction: string; channel: string; purpose: string | null; status: string; about: string | null; text: string | null }[];
  calls: { at: string; direction: string; purpose: string; duration_seconds: number | null; recorded: boolean }[];
};

export const api = {
  departments: () => call<Department[]>("/public/departments"),
  doctors: (departmentId: string) => call<Doctor[]>(`/public/doctors?department_id=${departmentId}`),
  slots: (doctorId: string, day: string) => call<Slot[]>(`/public/slots?doctor_id=${doctorId}&day=${day}`),
  requestOtp: (phone: string, language: string, purpose: "booking" | "manage") =>
    call<{ challenge_id: string; expires_in_seconds: number; dev_code?: string | null }>("/public/otp", {
      method: "POST",
      body: JSON.stringify({ phone, language, purpose }),
    }),
  verifyOtp: (challengeId: string, code: string) =>
    call<{ token: string; expires_in_seconds: number; phone_masked: string }>("/public/otp/verify", {
      method: "POST",
      body: JSON.stringify({ challenge_id: challengeId, code }),
    }),
  book: (token: string, body: unknown) =>
    call<Appointment>("/public/appointments", { method: "POST", body: JSON.stringify(body) }, token),
  myAppointments: (token: string) => call<Appointment[]>("/public/my-appointments", {}, token),
  cancel: (token: string, id: string) =>
    call<Appointment>(`/public/appointments/${id}/cancel`, { method: "POST" }, token),
  consents: (token: string) => call<ConsentState[]>("/public/consents", {}, token),
  changeConsent: (token: string, channel: string, action: "granted" | "withdrawn",
    purpose: "appointment_reminders" | "follow_up_care" = "appointment_reminders") =>
    call<ConsentState[]>(
      "/public/consents",
      { method: "POST", body: JSON.stringify({ channel, purpose, action }) },
      token,
    ),
  dataRequests: (token: string) => call<DataRequest[]>("/public/data-requests", {}, token),
  phonePatients: (token: string) => call<PhonePatient[]>("/public/data-requests/patients", {}, token),
  raiseDataRequest: (token: string, body: { kind: DataRequestKind; patient_id: string | null; details: string }) =>
    call<DataRequest>("/public/data-requests", { method: "POST", body: JSON.stringify(body) }, token),
  myData: (token: string, id: string) => call<MyData>(`/public/data-requests/${id}/data`, {}, token),
};
