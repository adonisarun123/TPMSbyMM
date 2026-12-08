from datetime import time
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Values that are public (in this repository or its Terraform) and so never count as secrets.
KNOWN_PLACEHOLDERS = ("change-me", "dev-", "set-after-provider-signup", "placeholder")


class Settings(BaseSettings):
    """All runtime settings. Every environment variable is prefixed MMPMS_."""

    model_config = SettingsConfigDict(env_prefix="MMPMS_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "staging", "production"] = "dev"
    database_url: str = "postgresql+psycopg://mmpms:mmpms@localhost:55432/mmpms"
    # The CA (PEM) that signed the database servers' certificate. Outside development the URL must
    # say sslmode=verify-full, so the app only talks to our own servers, over TLS.
    database_ca_cert: str = ""

    # Staff authentication
    auth_mode: Literal["dev", "cognito"] = "dev"
    dev_jwt_secret: str = "change-me-dev-only-secret-at-least-32-chars"  # noqa: S105 - development default, refused in production
    cognito_region: str = "ap-south-1"
    cognito_user_pool_id: str = ""
    cognito_client_id: str = ""

    # Signs patient booking sessions and hashes OTP codes.
    app_secret: str = "change-me-app-secret-at-least-32-characters"  # noqa: S105 - development default, refused in production

    # Queue and storage
    queue_backend: Literal["memory", "aws"] = "memory"
    jobs_queue_url: str = ""
    aws_region: str = "ap-south-1"
    aws_endpoint_url_sqs: str | None = None
    aws_endpoint_url_s3: str | None = None
    audit_bucket: str = "mmpms-audit-archive"

    # Providers
    whatsapp_provider: Literal["mock", "meta"] = "mock"
    allow_mock_providers: bool = False  # production refuses mock providers unless this is set
    sms_provider: Literal["mock", "exotel"] = "mock"  # exotel: the same account as calls (MMPMS_EXOTEL_*)
    exotel_sms_sender: str = ""  # the hospital's DLT header (sender ID), e.g. CTYHSP
    sms_dlt_entity_id: str = ""  # the hospital's DLT principal entity ID
    whatsapp_webhook_secret: str = "dev-whatsapp-webhook-secret"  # noqa: S105 - development default, refused in production
    sms_webhook_secret: str = "dev-sms-webhook-secret"  # noqa: S105 - development default, refused in production
    meta_phone_number_id: str = ""
    meta_access_token: str = ""
    meta_graph_version: str = "v21.0"

    # Telephony (phase 2)
    telephony_provider: Literal["mock", "exotel"] = "mock"
    telephony_webhook_token: str = "dev-telephony-webhook-token"  # noqa: S105 - development default, refused in production
    exotel_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_subdomain: str = "api.in.exotel.com"  # Mumbai cluster
    exotel_users_host: str = "ccm-api.in.exotel.com"  # Users API (agent availability), Mumbai cluster
    exotel_caller_id: str = ""  # the hospital's ExoPhone
    exotel_reminder_flow_url: str = ""  # the Exotel flow that plays reminder calls
    voice_retry_minutes: int = 30  # one retry if a reminder call isn't answered
    # How long Exotel's Connect applet rings each agent. A ring this long that nobody answers is a
    # missed call and sets the agent to away; a shorter one ended because someone else answered or
    # the caller hung up. Keep it equal to the applet's setting.
    agent_ring_seconds: int = Field(default=20, ge=5, le=120)
    public_api_url: str = "http://localhost:8000"  # where providers send status callbacks
    # Recordings are only fetched from these URL prefixes (protects against SSRF).
    recording_url_prefixes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["https://mock-telephony.local/recordings/"])
    recordings_bucket: str = "mmpms-recordings"
    recording_url_seconds: int = 300
    recording_max_bytes: int = 200 * 1024 * 1024
    agent_recording_days: int = 7  # agents may replay their own calls for this long

    # Agent presence
    valkey_url: str = "redis://localhost:56379/0"
    heartbeat_timeout_seconds: int = 60
    ws_recheck_seconds: int = 30  # how often an open agent socket re-checks the token and account
    wrap_up_seconds: int = 45

    # Reports: service targets the supervisors are measured against
    call_answer_sla_seconds: int = 30  # an inbound call counts as on target if answered this fast
    call_answer_sla_target: float = 0.8  # share of inbound calls that should be on target
    callback_sla_hours: int = 4  # call-list tasks should be closed within this

    # Break-glass access
    break_glass_minutes: int = 30
    break_glass_reauth_minutes: int = 5

    # Messaging rules. Times are in the hospital's time zone.
    hospital_name: str = "City Hospital"
    hospital_phone: str = "+911234567890"
    meta_verify_token: str = "dev-meta-verify-token"  # noqa: S105 - development default, refused in production
    timezone: str = "Asia/Kolkata"
    send_window_start: time = time(9, 0)
    send_window_end: time = time(20, 0)
    sms_fallback_minutes: int = 15
    reminder_offsets_hours: Annotated[list[int], NoDecode] = Field(default_factory=lambda: [24, 2])
    # Days after a visit to send the follow-up message (only to phones that agreed to follow-ups); 0 = off.
    follow_up_after_days: int = Field(default=3, ge=0, le=30)
    delay_notice_gap_minutes: int = 20  # one "doctor is running late" notice per session within this

    # Patient OTP
    otp_ttl_minutes: int = 10
    otp_max_attempts: int = 5
    otp_max_requests_per_10_min: int = 3
    otp_max_requests_per_day: int = 10  # per phone; caps guessing and texts to one phone
    booking_session_minutes: int = 20

    # Booking rules
    booking_lead_minutes: int = 30
    booking_horizon_days: int = 30
    online_bookings_per_phone: int = 4  # upcoming online bookings one phone may hold (a family)

    # Audit export
    audit_export_batch_limit: int = 5000

    # Data-principal requests (DPDP Act). Rule 14(3) of the DPDP Rules, 2025 allows at most 90 days
    # for a grievance; the same target is used for access, correction and erasure.
    data_request_due_days: int = Field(default=30, ge=1, le=90)
    data_request_open_limit: int = 5  # open requests one phone may have at once
    data_access_download_days: int = 30  # how long a patient can view their data after release

    # Retention (services/retention.py, daily). Sign-in codes must outlive the 24-hour rate limit.
    otp_retention_days: int = Field(default=30, ge=2, le=365)
    webhook_retention_days: int = Field(default=30, ge=7, le=365)
    # Grievances must be answered within 90 days, so a call's recording outlives that. Must match
    # recording_retention_days in Terraform, where S3 deletes the audio itself.
    recording_retention_days: int = Field(default=180, ge=91, le=3650)

    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173", "http://localhost:5174"])

    @field_validator("cors_origins", "reminder_offsets_hours", "recording_url_prefixes", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("dev_jwt_secret", "app_secret")
    @classmethod
    def _long_secret(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("secrets must be at least 32 characters")
        return value

    @model_validator(mode="after")
    def _no_dev_secrets_outside_dev(self) -> "Settings":
        if self.env in ("staging", "production"):
            # dev_jwt_secret is not checked: development tokens are never accepted outside dev.
            for name in ("app_secret", "whatsapp_webhook_secret", "sms_webhook_secret", "meta_verify_token",
                         "telephony_webhook_token"):
                value = getattr(self, name)
                # Webhook secrets sign what providers send us: a guessable one lets anyone forge events.
                if value.startswith(KNOWN_PLACEHOLDERS) or len(value) < 24:
                    raise ValueError(f"MMPMS_{name.upper()} must be set to a real secret in {self.env}")
            if self.auth_mode != "cognito":
                raise ValueError("staff sign-in must use Cognito outside development")
            if "exotel" in (self.sms_provider, self.telephony_provider) and not (
                    self.exotel_sid and self.exotel_api_key and self.exotel_api_token):
                raise ValueError("Exotel needs MMPMS_EXOTEL_SID, MMPMS_EXOTEL_API_KEY and MMPMS_EXOTEL_API_TOKEN")
            if self.sms_provider == "exotel" and not (self.exotel_sms_sender and self.sms_dlt_entity_id):
                raise ValueError("SMS through Exotel needs MMPMS_EXOTEL_SMS_SENDER and MMPMS_SMS_DLT_ENTITY_ID")
        if self.env == "production":
            # Both go into every message patients receive; the defaults are made up.
            defaults = type(self).model_fields
            for name in ("hospital_name", "hospital_phone"):
                if getattr(self, name) == defaults[name].default:
                    raise ValueError(f"set MMPMS_{name.upper()} to the hospital's own in production")
            if "sslmode=verify-full" not in self.database_url or "BEGIN CERTIFICATE" not in self.database_ca_cert:
                raise ValueError(f"the database connection must be TLS with sslmode=verify-full and "
                                 f"MMPMS_DATABASE_CA_CERT set in {self.env}")
        if self.env == "production" and not self.allow_mock_providers:
            mocks = [name for name, value in (("WhatsApp", self.whatsapp_provider), ("SMS", self.sms_provider),
                                              ("telephony", self.telephony_provider)) if value == "mock"]
            if mocks:
                raise ValueError(f"production can't use mock providers ({', '.join(mocks)}); set "
                                 "MMPMS_ALLOW_MOCK_PROVIDERS=true only for a deliberate partial launch")
        return self

    @property
    def is_dev(self) -> bool:
        return self.env in ("dev", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
