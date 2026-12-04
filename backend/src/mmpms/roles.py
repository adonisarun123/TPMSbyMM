"""Staff roles and what each may do. Change access rules here, in one place."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "ADMIN"  # manages staff and settings; no patient data
    SUPERVISOR = "SUPERVISOR"
    AGENT = "AGENT"
    FRONT_DESK = "FRONT_DESK"
    DOCTOR = "DOCTOR"
    AUDITOR = "AUDITOR"  # reads the audit log only; no patient data


VIEW_PATIENTS = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK, Role.DOCTOR})
MANAGE_APPOINTMENTS = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})
RECORD_CONSENT = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})
WORK_CALL_LIST = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})
WORK_INBOX = frozenset({Role.SUPERVISOR, Role.AGENT})
READ_AUDIT = frozenset({Role.AUDITOR})
MANAGE_STAFF = frozenset({Role.ADMIN})
