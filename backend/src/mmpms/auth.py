"""Staff and patient-session authentication.

Staff identity always comes from a verified token, never from the request body.
In production tokens are AWS Cognito access tokens; in development a local signer
issues tokens of the same shape for seeded staff.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

import jwt
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.config import get_settings
from mmpms.errors import Forbidden, Unauthorized
from mmpms.models import StaffUser
from mmpms.roles import Role

DEV_ISSUER = "mmpms-dev"
BOOKING_ISSUER = "mmpms-booking"


@dataclass(frozen=True)
class StaffPrincipal:
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    branch_id: uuid.UUID | None
    department_id: uuid.UUID | None = None
    auth_time: datetime | None = None  # when they last signed in with password and MFA
    expires_at: int = 0  # token expiry, unix seconds


@dataclass(frozen=True)
class BookingSession:
    phone: str
    purpose: str


# ------------------------------------------------------------------ staff tokens
@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    s = get_settings()
    url = f"https://cognito-idp.{s.cognito_region}.amazonaws.com/{s.cognito_user_pool_id}/.well-known/jwks.json"
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def issue_dev_token(staff: StaffUser, minutes: int = 60) -> str:
    settings = get_settings()
    if not settings.is_dev:
        raise Forbidden("development sign-in is disabled")
    now = timeutil.now()
    claims = {
        "iss": DEV_ISSUER,
        "sub": str(staff.id),
        "token_use": "access",
        "cognito:groups": [staff.role],
        "auth_time": int(now.timestamp()),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=minutes)).timestamp()),
    }
    return jwt.encode(claims, settings.dev_jwt_secret, algorithm="HS256")


# Token times are checked against the app clock (real time in production, fixed in tests).
_NO_TIME_CHECKS = {"verify_exp": False, "verify_iat": False, "verify_nbf": False}


def _check_expiry(claims: dict) -> dict:
    if int(claims["exp"]) <= int(timeutil.now().timestamp()):
        raise jwt.ExpiredSignatureError("token has expired")
    return claims


def _decode_staff_token(token: str) -> dict:
    settings = get_settings()
    try:
        if settings.auth_mode == "dev":
            return _check_expiry(jwt.decode(
                token, settings.dev_jwt_secret, algorithms=["HS256"], issuer=DEV_ISSUER,
                options={"require": ["exp", "sub", "iss"], **_NO_TIME_CHECKS},
            ))
        issuer = f"https://cognito-idp.{settings.cognito_region}.amazonaws.com/{settings.cognito_user_pool_id}"
        key = _jwks_client().get_signing_key_from_jwt(token).key
        claims = _check_expiry(jwt.decode(token, key, algorithms=["RS256"], issuer=issuer,
                                          options={"require": ["exp", "sub"], **_NO_TIME_CHECKS}))
        if claims.get("client_id") != settings.cognito_client_id:
            raise Unauthorized("token was issued for another app")
        return claims
    except jwt.PyJWTError as exc:
        raise Unauthorized("invalid or expired token") from exc


def authenticate_staff(session: Session, token: str) -> StaffPrincipal:
    settings = get_settings()
    claims = _decode_staff_token(token)
    if claims.get("token_use") != "access":
        raise Unauthorized("an access token is required")

    if settings.auth_mode == "dev":
        staff = session.get(StaffUser, uuid.UUID(claims["sub"]))
    else:
        staff = session.query(StaffUser).filter_by(external_sub=claims["sub"]).one_or_none()

    # The staff row is checked on every request, so disabling someone takes effect at once.
    if staff is None or not staff.is_active:
        raise Unauthorized("this account is not active")
    if staff.role not in claims.get("cognito:groups", []):
        raise Forbidden("your sign-in group does not match your role")
    auth_time = datetime.fromtimestamp(int(claims["auth_time"]), UTC) if claims.get("auth_time") else None
    if auth_time and staff.last_auth_time != auth_time:
        # The first request after each sign-in records it. (Failed sign-ins stay in Cognito.)
        from mmpms import audit  # imported here: audit imports nothing from auth, but keep auth light

        staff.last_auth_time = auth_time
        audit.record(session, audit.Actor.staff(staff.id), "auth.signed_in", entity_type="staff",
                     entity_id=staff.id, details={"auth_time": auth_time.isoformat()})
    return StaffPrincipal(staff.id, staff.email, staff.full_name, Role(staff.role), staff.branch_id,
                          staff.department_id, auth_time, int(claims["exp"]))


def require_role(principal: StaffPrincipal, allowed: frozenset[Role]) -> None:
    if principal.role not in allowed:
        raise Forbidden("your role does not allow this")


# ------------------------------------------------------------------ patient booking sessions
def issue_booking_session(phone: str, purpose: str) -> tuple[str, int]:
    settings = get_settings()
    now = timeutil.now()
    ttl = settings.booking_session_minutes * 60
    claims = {
        "iss": BOOKING_ISSUER,
        "sub": phone,
        "purpose": purpose,
        "iat": int(now.timestamp()),
        "exp": int(now.timestamp()) + ttl,
    }
    return jwt.encode(claims, settings.app_secret, algorithm="HS256"), ttl


def verify_booking_session(token: str) -> BookingSession:
    try:
        claims = _check_expiry(jwt.decode(
            token, get_settings().app_secret, algorithms=["HS256"], issuer=BOOKING_ISSUER,
            options={"require": ["exp", "sub", "iss"], **_NO_TIME_CHECKS},
        ))
    except jwt.PyJWTError as exc:
        raise Unauthorized("your session has expired; verify your phone number again") from exc
    return BookingSession(phone=claims["sub"], purpose=claims.get("purpose", "booking"))
