# Incident response

## Who to involve

Fill this in before go-live and keep it current.

| Role | Name | Phone | Email |
|---|---|---|---|
| Incident lead (on-call engineer) | | | |
| Hospital IT head | | | |
| Grievance officer (DPDP) | | | |
| Privacy officer | | | |
| CERT-In point of contact | | | |

## First hour

1. **Contain.** Disable affected staff accounts from the PMS (Staff → Disable signs them out
   everywhere at once). Revoke leaked keys in AWS and the providers. Block abusive sources in the
   WAF. Don't delete anything: evidence matters.
2. **Preserve evidence.** The audit log is sealed into S3 Object Lock every 5 minutes and can't be
   changed. Also keep CloudTrail (API activity), CloudWatch logs (180 days) and the load balancer
   and WAF logs. Note the time you first learned of the incident: reporting deadlines run from it.
3. **Decide if it's reportable** (below), and start the clock.

## Reporting

- **CERT-In:** cyber security incidents of the reportable types (for example unauthorised access,
  data breaches, ransomware, compromise of critical systems) must be reported **within 6 hours** of
  noticing them. Ordinary hardware or AZ failures are not reportable.
- **DPDP Act:** a personal data breach must be reported to the Data Protection Board and to each
  affected person, in the form and time the DPDP Rules set. The grievance officer leads the patient
  communication.
- Keep a written record of what was reported, to whom, and when.

## After the incident

Within a week: a blameless review covering the timeline, cause, impact (which patients and data),
what worked, and the changes that stop it happening again. File it with the evidence.

## Useful queries

Everything one staff member did, from the PMS audit log screen (filter by staff ID), or:

```sql
SELECT occurred_at, action, entity_type, entity_id, patient_id, ip
  FROM audit_logs WHERE actor_id = '<staff uuid>' ORDER BY occurred_at;
```

Everyone who opened one patient's record:

```sql
SELECT occurred_at, actor_id, action, grant_id, ip
  FROM audit_logs WHERE patient_id = '<patient uuid>' ORDER BY occurred_at;
```
