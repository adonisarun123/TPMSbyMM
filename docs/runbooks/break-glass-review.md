# Break-glass review

Records of patients seen in a sensitive department are restricted to that department's doctors.
Anyone else who needs one for care can open it for 30 minutes after giving a reason and signing
in again. Access is never held up for approval; it's checked afterwards.

## Every working day

1. The alert email (CloudWatch alarm "break-glass") says a grant was made. Sign in to the PMS as
   the auditor and open **Break-glass reviews**.
2. For each grant waiting for review, check:
   - Does the reason fit what the staff member was doing? Compare with the patient's timeline and
     calls at that time (ask the department if needed).
   - Did they only view what they needed? Every view during the grant is in the audit log with the
     grant's ID (Audit log → filter by patient).
3. Mark it **Justified** or **Not justified**, with a short note. Reviews can't be changed later.

## When it's not justified

Follow the hospital's HR and privacy policy. The platform only records the outcome. If patient
data may have been misused, treat it as an incident (incident-response.md): it may be a personal
data breach under the DPDP Act.

## Frequent use

A second alarm ("break-glass-frequent") fires when one person uses break-glass more than 3 times
in 7 days. Talk to their manager: it often means their normal access is wrong (for example a
doctor who should be linked to the sensitive department in Staff → Edit).

## Access given by an admin

A doctor linked to a sensitive department opens that department's restricted records without
break-glass, and admins set that link. So the "sensitive-access" alarm fires whenever an admin
creates such a doctor account, moves a doctor into a sensitive department, re-enables one, or marks
a sensitive department as not sensitive (which opens its records to every member of staff). Check
each against a request from the department head: the audit log has
`staff.sensitive_access_granted` (or `department.updated`) with the admin's name. If nobody asked
for it, disable the account or undo the change, and treat it as an incident.
