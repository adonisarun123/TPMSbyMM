"""Aggregate reports: call handling, callbacks, message delivery and bookings."""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from mmpms import timeutil
from mmpms.api.deps import DbSession, staff_with
from mmpms.auth import StaffPrincipal
from mmpms.roles import VIEW_REPORTS
from mmpms.services import analytics

router = APIRouter(prefix="/api", tags=["staff"])


@router.get("/reports")
def reports(start: date | None = Query(default=None, alias="from"), end: date | None = Query(default=None, alias="to"),
            _: StaffPrincipal = Depends(staff_with(VIEW_REPORTS)), db: Session = DbSession) -> dict[str, Any]:
    """Defaults to the last 7 days, today included."""
    end = end or timeutil.to_local(timeutil.now()).date()
    start = start or end - timedelta(days=6)
    return analytics.report(db, start, end)
