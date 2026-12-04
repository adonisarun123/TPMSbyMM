from collections.abc import Callable, Iterator

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from mmpms.auth import BookingSession, StaffPrincipal, authenticate_staff, require_role, verify_booking_session
from mmpms.db import session_scope
from mmpms.errors import Unauthorized
from mmpms.roles import Role


def get_db() -> Iterator[Session]:
    """One transaction per request: committed if the request succeeds, rolled back if it fails.

    Always used with scope="function", so the commit finishes before the response is sent.
    Otherwise a fast client could act on a response (say, verify an OTP) before its data exists.
    """
    with session_scope() as session:
        yield session


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("sign in first")
    return authorization.split(" ", 1)[1].strip()


def current_staff(authorization: str | None = Header(default=None),
                  db: Session = Depends(get_db, scope="function")) -> StaffPrincipal:
    return authenticate_staff(db, _bearer(authorization))


def staff_with(allowed: frozenset[Role]) -> Callable[..., StaffPrincipal]:
    def dependency(principal: StaffPrincipal = Depends(current_staff)) -> StaffPrincipal:
        require_role(principal, allowed)
        return principal
    return dependency


def booking_session(authorization: str | None = Header(default=None)) -> BookingSession:
    return verify_booking_session(_bearer(authorization))


# Use this in routes: `db: Session = DbSession`.
DbSession = Depends(get_db, scope="function")
