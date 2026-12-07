# Data requests and grievances

Patients can ask to see their data, have it corrected or erased, or raise a grievance, under the
Digital Personal Data Protection Act, 2023. They do it on the booking website (My bookings → Your
data and privacy) after confirming their phone with a code, or at the desk, where staff log it
from the patient's record (Log data request). Each request gets a reference (DR1001, …) and a due
date.

The grievance officer works them in the PMS under **Data requests**. In this system the officer is
anyone with the AUDITOR role; change `HANDLE_DATA_REQUESTS` in `backend/src/mmpms/roles.py` if the
hospital names someone else.

## Deadlines

- Rule 14(3) of the DPDP Rules, 2025 allows **at most 90 days** to respond to a grievance. The
  Act sets no fixed deadline for access, correction or erasure; the same target is used for all.
- The target is `MMPMS_DATA_REQUEST_DUE_DAYS` (default 30, and the system refuses anything over 90).
- Every morning at 09:00 IST the worker checks for open requests past their due date. Each one
  raises the **data-request-overdue** alarm and shows as "overdue" in the PMS.
- The rights and grievance provisions of the Rules apply from May 2027. Confirm dates and wording
  with the hospital's legal adviser; this runbook is not legal advice.

## Working a request

1. Read the request. **Start** it so the patient sees it is being worked on.
2. Check who asked. The page shows how the phone that asked is linked to the patient (`self`,
   `guardian`, `family`, `caretaker`). For anything other than `self` or `guardian` (a parent of a
   minor), confirm the requester's identity and authority before releasing or changing anything,
   for example by calling the patient's own number or asking them to visit the desk with ID.
3. Act on it (below), then **Complete** or **Decline** with a resolution. The patient reads the
   resolution on the website, so write it for them: what was done, or why not, and how to take it
   further (the Data Protection Board of India) if they are not satisfied.

### Access ("See their data")

**Release data** lets the phone that asked view everything this system holds about that patient
for 30 days (`MMPMS_DATA_ACCESS_DOWNLOAD_DAYS`): details, phone numbers, appointments, consent
history, messages and calls. The patient can print it or save it as a PDF. The summary is built
each time it is opened; every view is in the audit log. Clinical records kept in other hospital
systems are not included; say so in the resolution if the patient asked for them.

### Correction

Ask the front desk to fix the record (Patients → the patient → **Correct details**), giving the
request reference as the reason. The audit log records which fields changed, who changed them and
why. Then complete the request.

### Erasure

The hospital must keep some records by law (medical records and the audit trail), so erasure here
means stopping further use rather than deleting everything:

1. Withdraw every consent on the patient's phone numbers (patient record → each channel →
   Withdraw). Reminders and messages stop before the next send.
2. Cancel future appointments only if the patient asked for that too.
3. If the record is a duplicate, have a supervisor merge it into the one kept.
4. In the resolution, list what was stopped and what is kept, and for how long:
   - deleted automatically: sign-in code records and raw provider messages after 30 days, call
     recordings after 180 days (the settings table in the README has the current values);
   - kept: the patient record, appointments, messages, consent history and the audit log, which
     the hospital must keep (medical records rules; the audit log for at least 180 days under
     CERT-In, locked for `audit_retention_days`);
   - database backups hold everything for 35 days in Mumbai and 60 days in Hyderabad, then go.

Deleting rows by hand is not supported: appointments, consent history and the audit log are
linked, and the audit log and consent history can't be changed.

### Grievance

Investigate, then complete it with what was done. If it is about a break-glass access, also check
**Break-glass reviews**.

## Not yet covered

- Patients are not sent a WhatsApp or SMS when their request is resolved; they see it on the
  website. Adding a message needs a new template registered with Meta and on DLT.
- Nomination (Rule 14(4): a person naming someone to act for them) is handled by the desk on
  proof, not in the system.
