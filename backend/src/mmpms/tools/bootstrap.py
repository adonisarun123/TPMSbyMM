"""Set up a new environment's database, after its migrations. Safe to run more than once.

    python -m mmpms.tools.bootstrap --admin-email admin@hospital.in --admin-name "Anita Sharma"

On AWS, run it once as a one-off ECS task with the backend image (see the README, "Deploying").
It adds only what the PMS can't create for itself, and nothing made up:
  - the hospital's branch, named from MMPMS_HOSPITAL_NAME;
  - the system message templates (booking confirmation, reminders, the sign-in code, the delay
    notice, follow-ups), in use with the WhatsApp names and placeholder DLT IDs from the seed.
    Before go-live, put the real IDs in through PMS -> Message templates
    (docs/runbooks/message-templates.md);
  - the first admin, if there is no active admin yet: created in Cognito, which emails them a
    temporary password, and in the PMS. Everyone else is added by that admin in the PMS.
Departments, doctors and their hours are entered by the admin in the PMS.
"""

import argparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from mmpms import audit
from mmpms.audit import SYSTEM
from mmpms.config import get_settings
from mmpms.db import session_scope
from mmpms.models import StaffUser
from mmpms.seed import ensure_branch, ensure_system_templates
from mmpms.services.identity import get_identity


def run(session: Session, admin_email: str, admin_name: str) -> list[str]:
    done: list[str] = []
    branch = ensure_branch(session, get_settings().hospital_name)
    added = ensure_system_templates(session)
    if added:
        done.append(f"added {added} system message templates (placeholder provider IDs: replace before go-live)")
        audit.record(session, SYSTEM, "bootstrap.templates_added", details={"count": added})

    email = admin_email.strip().lower()
    admins = session.scalars(select(StaffUser).where(StaffUser.role == "ADMIN", StaffUser.is_active.is_(True))).all()
    if admins:
        done.append(f"an admin already exists ({', '.join(a.email for a in admins)}); none added")
    elif session.scalars(select(StaffUser).where(StaffUser.email == email)).first():
        raise SystemExit(f"{email} is already a staff member with another role; choose another email")
    else:
        sub = get_identity().create_user(email, admin_name.strip(), "ADMIN")
        admin = StaffUser(email=email, full_name=admin_name.strip(), role="ADMIN", branch_id=branch.id,
                          external_sub=sub, is_active=True)
        session.add(admin)
        session.flush()
        audit.record(session, SYSTEM, "bootstrap.admin_created", entity_type="staff", entity_id=admin.id)
        done.append(f"created the first admin, {email} (Cognito emails them a temporary password)")
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up a new environment's database (after migrations).")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-name", required=True)
    args = parser.parse_args()
    if len(args.admin_name.strip()) < 2 or "@" not in args.admin_email:
        raise SystemExit("give the first admin's work email and full name")
    with session_scope() as session:
        done = run(session, args.admin_email, args.admin_name)
    for line in done or ["nothing to do: this environment is already set up"]:
        print(line)
    print("Next: the admin signs in to the PMS and adds departments, doctors, hours and staff.")


if __name__ == "__main__":
    main()
