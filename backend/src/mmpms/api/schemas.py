import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["en", "hi"]
Sex = Literal["female", "male", "other", "unknown"]
Channel = Literal["whatsapp", "sms", "voice", "email"]
Purpose = Literal["appointment_reminders", "service_updates", "marketing", "follow_up_care"]
ConsentAction = Literal["granted", "withdrawn"]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------ public booking
class DepartmentOut(Out):
    id: uuid.UUID
    name: str


class DoctorOut(Out):
    id: uuid.UUID
    full_name: str
    department_id: uuid.UUID


class SlotOut(BaseModel):
    starts_at: datetime
    local_time: str


class OtpRequestIn(BaseModel):
    phone: str = Field(min_length=6, max_length=20)
    purpose: Literal["booking", "manage"] = "booking"
    language: Language = "en"


class OtpRequestOut(BaseModel):
    challenge_id: uuid.UUID
    expires_in_seconds: int
    dev_code: str | None = None  # only in development, so the flow can be tried without a phone


class OtpVerifyIn(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(min_length=4, max_length=8)


class OtpVerifyOut(BaseModel):
    token: str
    expires_in_seconds: int
    phone_masked: str


class PatientIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date
    sex: Sex = "unknown"
    preferred_language: Language = "en"


class ReminderConsentIn(BaseModel):
    whatsapp: bool = False
    sms: bool = False
    voice: bool = False  # automated reminder calls
    # A message a few days after the visit, by whichever of WhatsApp and SMS were chosen above.
    # A separate purpose (follow-up care), asked for with its own unticked box.
    follow_up: bool = False


class PublicBookingIn(BaseModel):
    doctor_id: uuid.UUID
    starts_at: datetime
    patient: PatientIn
    booking_for: Literal["self", "child", "family"] = "self"
    consent: ReminderConsentIn
    notice_version: str = Field(min_length=1, max_length=40)


class PublicAppointmentOut(BaseModel):
    id: uuid.UUID
    reference: str
    starts_at: datetime
    ends_at: datetime
    status: str
    doctor_name: str
    department_name: str
    patient_first_name: str


class ConsentChangeIn(BaseModel):
    channel: Channel
    purpose: Purpose
    action: ConsentAction


class ConsentStateOut(BaseModel):
    channel: str
    purpose: str
    action: str


# ------------------------------------------------------------------ staff
class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    branch_id: uuid.UUID | None


class PatientSummaryOut(BaseModel):
    id: uuid.UUID
    mrn: str
    full_name: str
    date_of_birth: date | None
    phones_masked: list[str]
    restricted: bool = False  # opening the record needs break-glass access


class PatientCreateIn(PatientIn):
    phone: str = Field(min_length=6, max_length=20)
    relation: Literal["self", "guardian", "family", "caretaker"] = "self"


class ContactConsentOut(BaseModel):
    channel: str
    purpose: str
    action: str


class ContactOut(BaseModel):
    contact_point_id: uuid.UUID
    phone_masked: str
    relation: str
    is_primary: bool
    verified: bool
    consents: list[ContactConsentOut]


class PatientDetailOut(BaseModel):
    id: uuid.UUID
    mrn: str
    full_name: str
    date_of_birth: date | None
    sex: str
    preferred_language: str
    contacts: list[ContactOut]
    # Set when this record is restricted and the viewer opened it with break-glass access. Seconds, not a
    # time of day, so a screen whose clock is off still closes the record when the server does.
    access_seconds_left: int | None = None


class TimelineItemOut(BaseModel):
    at: datetime
    kind: Literal["appointment", "message", "consent", "call_task", "data_request"]
    summary: str
    details: dict[str, Any] = {}


class StaffConsentIn(BaseModel):
    contact_point_id: uuid.UUID
    channel: Channel
    purpose: Purpose
    action: ConsentAction
    source: Literal["phone", "desk"]
    given_by: Literal["self", "guardian"] = "self"


class AppointmentOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    mrn: str
    doctor_id: uuid.UUID | None  # None when restricted
    doctor_name: str
    department_name: str
    starts_at: datetime
    ends_at: datetime
    status: str
    source: str
    contact_point_id: uuid.UUID
    contact_masked: str
    restricted: bool = False  # in a sensitive department this viewer may not see


class StaffBookingIn(BaseModel):
    patient_id: uuid.UUID
    contact_point_id: uuid.UUID
    doctor_id: uuid.UUID
    starts_at: datetime


class CancelIn(BaseModel):
    reason: str = Field(min_length=2, max_length=200)


class RescheduleIn(BaseModel):
    starts_at: datetime


class CallTaskOut(BaseModel):
    id: uuid.UUID
    reason: str
    status: str
    created_at: datetime
    patient_id: uuid.UUID
    patient_name: str
    mrn: str
    appointment: AppointmentOut | None


class InboxItemOut(BaseModel):
    message_id: uuid.UUID
    received_at: datetime
    text: str | None
    button_payload: str | None
    phone_masked: str
    patient_id: uuid.UUID | None
    patient_name: str | None
    appointment_id: uuid.UUID | None
    reply_window_open: bool


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class AuditEntryOut(Out):
    id: int
    occurred_at: datetime
    actor_type: str
    actor_id: str | None
    action: str
    entity_type: str | None
    entity_id: str | None
    patient_id: uuid.UUID | None
    grant_id: uuid.UUID | None  # set when the action happened under a break-glass grant
    ip: str | None
    details: dict[str, Any]
    actor_name: str | None = None  # the staff member's name, for staff actors


class StaffOut(Out):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool


# ------------------------------------------------------------------ phase 4: data requests
DataRequestKind = Literal["access", "correction", "erasure", "grievance"]


class DataRequestIn(BaseModel):
    kind: DataRequestKind
    patient_id: uuid.UUID | None = None  # not needed for a grievance
    details: str = Field(min_length=5, max_length=2000)


class PhonePatientOut(BaseModel):
    id: uuid.UUID
    full_name: str


class PublicDataRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    kind: str
    status: str
    patient_name: str | None
    received_at: datetime
    due_at: datetime
    resolution: str | None
    resolved_at: datetime | None
    data_available_until: datetime | None  # access requests: when the released data stops showing


class StaffDataRequestIn(BaseModel):
    kind: DataRequestKind
    contact_point_id: uuid.UUID  # the patient's phone the reply goes to
    details: str = Field(min_length=5, max_length=2000)


class DataRequestDecisionIn(BaseModel):
    status: Literal["in_progress", "done", "rejected"]
    resolution: str | None = Field(default=None, max_length=2000)


class StaffDataRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    kind: str
    status: str
    channel: str
    details: str
    received_at: datetime
    due_at: datetime
    overdue: bool
    patient_id: uuid.UUID | None
    patient_mrn: str | None
    relation: str | None  # how the phone that asked is linked to the patient: self, guardian, ...
    phone_masked: str
    raised_by: str | None
    handled_by: str | None
    resolution: str | None
    resolved_at: datetime | None


class PatientCorrectionIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    date_of_birth: date | None = None
    sex: Sex | None = None
    preferred_language: Language | None = None
    reason: str = Field(min_length=3, max_length=200)  # e.g. the data request reference


# ------------------------------------------------------------------ message templates (maker-checker)
TemplatePurpose = Literal["appointment_reminders", "follow_up_care"]
SendRole = Literal["SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR"]


class TemplateDraftIn(BaseModel):
    key: str = Field(min_length=3, max_length=40)
    channel: Literal["whatsapp", "sms"]
    language: Language
    body: str = Field(min_length=10, max_length=1024)
    purpose: TemplatePurpose | None = None  # fixed for the system's own templates
    send_roles: list[SendRole] = Field(default_factory=list, max_length=4)
    description: str | None = Field(default=None, max_length=120)


class TemplateEditIn(BaseModel):
    body: str = Field(min_length=10, max_length=1024)
    purpose: TemplatePurpose | None = None
    send_roles: list[SendRole] = Field(default_factory=list, max_length=4)
    description: str | None = Field(default=None, max_length=120)


class TemplateReviewIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=500)
    # The checker confirms they read it for health information (tests, results, diagnoses,
    # treatments) and for anything only the patient should see. Required to approve.
    checked_for_health_information: bool = False


class TemplateActivateIn(BaseModel):
    provider_template_id: str = Field(min_length=1, max_length=512)


class TemplateVariableOut(BaseModel):
    name: str
    type: str
    max_len: int


class TemplateVersionOut(BaseModel):
    id: uuid.UUID
    key: str
    channel: str
    language: str
    version: int
    status: str
    description: str | None
    body: str
    provider_text: str  # as it is registered: {{1}} for WhatsApp, {#var#} for DLT
    variables: list[TemplateVariableOut]
    buttons: list[str]
    purpose: str
    category: str
    send_roles: list[str]
    is_system: bool
    provider_template_id: str | None
    drafted_by: str | None
    submitted_at: datetime | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class TemplateCatalogueVariableOut(BaseModel):
    name: str
    type: str
    max_len: int
    description: str


class TemplateCatalogueOut(BaseModel):
    variables: list[TemplateCatalogueVariableOut]
    # For each kind of message, the values it may use; system templates use their own kind,
    # new ones use "appointment".
    contexts: dict[str, list[str]]
    system_templates: dict[str, dict[str, str]]  # key -> {context, purpose}
    not_sent_by_hand: list[str]
    send_roles: list[str]
    max_body: dict[str, int]


# ------------------------------------------------------------------ sending from the patient record
class SendOptionContactOut(BaseModel):
    contact_point_id: uuid.UUID
    phone_masked: str
    relation: str
    consented: dict[str, list[str]]  # purpose -> channels this phone agreed to


class SendOptionTemplateOut(BaseModel):
    key: str
    description: str | None
    purpose: str
    channels: list[str]
    needs_appointment: bool


class SendOptionAppointmentOut(BaseModel):
    id: uuid.UUID
    starts_at: datetime
    status: str
    doctor_name: str
    department_name: str


class SendOptionsOut(BaseModel):
    language: str
    contacts: list[SendOptionContactOut]
    templates: list[SendOptionTemplateOut]
    appointments: list[SendOptionAppointmentOut]


class SendIn(BaseModel):
    patient_id: uuid.UUID
    contact_point_id: uuid.UUID
    template_key: str = Field(min_length=3, max_length=40)
    channels: list[Literal["whatsapp", "sms"]] = Field(min_length=1, max_length=2)
    appointment_id: uuid.UUID | None = None


class PreviewOut(BaseModel):
    channel: str
    language: str
    text: str


class SentOut(BaseModel):
    channel: str
    status: str  # sent, or failed when the provider refused it
    error_code: str | None


class DelayNoticeOut(BaseModel):
    at: datetime
    delay_minutes: int
    sent: int


class DelaySessionOut(BaseModel):
    start: str  # HH:MM, hospital time; identifies the session when sending
    end: str
    off_schedule: bool  # appointments outside today's schedule, grouped together (start and end are 00:00, 23:59)
    waiting: int  # appointments still ahead in this session
    reachable: int  # of those, phones that agreed to appointment messages by WhatsApp or SMS
    last_notice: DelayNoticeOut | None


class DelayDoctorOut(BaseModel):
    doctor_id: uuid.UUID
    doctor_name: str
    department_name: str
    sessions: list[DelaySessionOut]


class DelaySendIn(BaseModel):
    doctor_id: uuid.UUID
    session_start: str = Field(pattern=r"^\d{2}:\d{2}$")
    delay_minutes: int = Field(ge=5, le=240)


class DelaySentOut(BaseModel):
    recipients: int
    sent: int
    failed: int
    not_reached: int
    # Appointment times only, so staff can phone them; no patient details.
    not_reached_times: list[str]
    failed_times: list[str]
