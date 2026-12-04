"""Link every active staff member to the sign-in pool this environment uses.

Run after a disaster-recovery rebuild: the restored staff records still point at the old region's
Cognito users, and the new region's pool is empty. For each active staff member this finds their
account in the current pool, or creates it (Cognito emails them a temporary password; they set a new
password and authenticator app at first sign-in), puts them in their role's group, and records the
new user ID. Safe to run more than once.

    python -m mmpms.tools.sync_staff
(on AWS: run the migrate task with this as its command; it has the right database role and rights)
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import audit
from mmpms.audit import SYSTEM
from mmpms.db import session_scope
from mmpms.models import StaffUser
from mmpms.services.identity import IdentityAdmin, get_identity


@dataclass
class SyncReport:
    created: int = 0
    relinked: int = 0
    unchanged: int = 0


def sync_staff(session: Session, identity: IdentityAdmin) -> SyncReport:
    report = SyncReport()
    for member in session.scalars(select(StaffUser).where(StaffUser.is_active.is_(True)).order_by(StaffUser.email)):
        sub = identity.find_user(member.email)
        created = sub is None
        if sub is None:
            sub = identity.create_user(member.email, member.full_name, member.role)
        else:
            identity.ensure_group(member.email, member.role)
        if member.external_sub == sub:
            report.unchanged += 1
            continue
        member.external_sub = sub
        if created:
            report.created += 1
        else:
            report.relinked += 1
        audit.record(session, SYSTEM, "staff.relinked", entity_type="staff", entity_id=member.id,
                     details={"created_in_pool": created})
    return report


def main() -> None:
    with session_scope() as session:
        report = sync_staff(session, get_identity())
    print(f"Staff accounts: {report.created} created, {report.relinked} re-linked, {report.unchanged} already linked.")


if __name__ == "__main__":
    main()
