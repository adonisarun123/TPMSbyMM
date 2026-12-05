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

# Phase 2
TAKE_CALLS = frozenset({Role.SUPERVISOR, Role.AGENT})  # agent console, presence, screen pops
CLICK_TO_CALL = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})
# Who may play call recordings. Waiting for the client's decision; agents only hear their own
# calls from the last few days (agent_recording_days), supervisors hear all.
PLAY_RECORDINGS = frozenset({Role.SUPERVISOR, Role.AGENT})
PLAY_ALL_RECORDINGS = frozenset({Role.SUPERVISOR})
SEE_PRESENCE = frozenset({Role.SUPERVISOR})
# Break-glass: anyone who normally works with patients. ADMIN and AUDITOR never need patient data.
BREAK_GLASS = VIEW_PATIENTS
REVIEW_BREAK_GLASS = frozenset({Role.AUDITOR})

# Phase 3
MANAGE_SETUP = frozenset({Role.ADMIN})  # departments, doctors and schedules
RECORD_OUTCOME = frozenset({Role.SUPERVISOR, Role.FRONT_DESK, Role.AGENT, Role.DOCTOR})  # attended / no-show
MERGE_PATIENTS = frozenset({Role.SUPERVISOR})

# Phase 4
# The auditor doubles as the grievance officer: they decide data requests and release a
# patient's data, but see only what each request says, never the patient record itself.
HANDLE_DATA_REQUESTS = frozenset({Role.AUDITOR})
LOG_DATA_REQUESTS = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})  # for patients at the desk
CORRECT_PATIENTS = frozenset({Role.SUPERVISOR, Role.AGENT, Role.FRONT_DESK})  # fix name, date of birth, etc.
VIEW_REPORTS = frozenset({Role.ADMIN, Role.SUPERVISOR})  # counts and rates only, never a patient
# Messages. Each template also lists the roles that may send it by hand (chosen when it is drafted).
SEND_NOTIFICATIONS = VIEW_PATIENTS  # the send drawer on the patient record
# "Doctor is running late" to everyone waiting in a session. Staff with a department set only send
# for that department's doctors.
SEND_DELAY_NOTICES = frozenset({Role.SUPERVISOR, Role.FRONT_DESK})
VIEW_TEMPLATES = frozenset({Role.ADMIN, Role.AUDITOR})
MANAGE_TEMPLATES = frozenset({Role.ADMIN})  # maker: drafts, sends for review, turns on after the provider approves
APPROVE_TEMPLATES = frozenset({Role.AUDITOR})  # checker
