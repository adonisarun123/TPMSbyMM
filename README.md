# Hospital Omnichannel PMS, IVR and Notification Platform

Patient Management System (PMS) for hospital staff, an online booking website for patients, and
WhatsApp and SMS notifications, hosted on AWS Mumbai (`ap-south-1`) with disaster-recovery copies
in Hyderabad (`ap-south-2`). The system flows are in [docs/Omnichannel-PMS-System-Flows.pdf](docs/Omnichannel-PMS-System-Flows.pdf).

## What's built

Four phases, each on its own branch built on the one before: `phase-1/foundation-booking`, `phase-2/telephony`, `phase-3/operations`, `phase-4/compliance-analytics`. The last branch also carries the hardening after a security review.

| Area | What's built |
|---|---|
| Booking website | Department → doctor → slot → phone OTP → patient details and per-channel consent; "My bookings" to cancel and turn reminders on or off. English and Hindi. |
| PMS for staff | Appointments by day (confirm, cancel, reschedule), patient search, patient record with consent and timeline, staff booking, call list, WhatsApp inbox with 24-hour reply window, audit log viewer, staff list. Role-based menus. |
| Messaging | Booking confirmation and reminders (24 h and 2 h, pulled into 09:00–20:00 IST), WhatsApp first with SMS fallback after 15 minutes (SMS through Exotel on DLT templates, with delivery reports), button replies (confirm, reschedule), STOP/START, delivery statuses that only move forward, call list when nobody can be reached. |
| Consent | Append-only consent events per phone, channel and purpose; guardian consent for children; withdrawal from the website, WhatsApp or staff. |
| Audit | Every change and every view of patient data is logged in the same transaction; the log can't be edited; batches are sealed every 5 minutes into S3 Object Lock with a hash chain, and checked daily. |
| Infrastructure | Terraform for VPC, NAT instances, ALB + WAF, ECS on EC2 (Graviton), self-hosted PostgreSQL 16 with Patroni and pgBackRest, SQS, EventBridge Scheduler, S3 with replication to Hyderabad, KMS, Secrets Manager, Cognito (TOTP MFA), CloudTrail and alarms. |
| CI/CD | GitHub Actions: tests, builds and Terraform checks on every pull request; deploy to staging, then production after approval. |
| **Phase 2** · Calls | Exotel adapter (and a mock): inbound calls matched to patients, a screen pop on the agent's screen when they pick up, click-to-call that rings the agent first and never shows the patient's number, missed-call handling. |
| **Phase 2** · Presence | Agent console in the PMS (available, away, on a call, wrap-up) over a WebSocket with heartbeats; silent agents go offline within a minute; each agent's phone is switched on or off in Exotel (Users API) as they go available or away, one update per agent at a time; an agent is set to away only after a full unanswered ring; supervisors see a live board. Valkey carries presence and fans events out to every api task. |
| **Phase 2** · Recordings | Fetched only from the provider's known URLs (SSRF-safe), stored encrypted in S3 with a SHA-256, provider copy deleted where possible; playback through a 5-minute link that is logged before it's issued; agents hear only their own recent calls. |
| **Phase 3** · Reminder calls | For patients who chose voice and don't use WhatsApp: Exotel calls and reads the hospital, date and time in their language; 1 confirms, 2 reaches an agent (with a screen pop), 3 then 3 again cancels; one retry after 30 minutes, then an SMS. |
| **Phase 3** · Admin | Staff accounts created, edited, disabled (signed out everywhere at once) and authenticator resets, kept in step with Cognito; departments (with neutral public names for sensitive ones), doctors and weekly hours. |
| **Phase 3** · Front desk | Mark visits attended or no-show; supervisors merge duplicate patient records (old record points at the one kept). |
| **Phase 3** · Security | Every sign-in recorded in the audit log; the PMS signs out after 15 minutes without use (10 for admins and auditors); 35 days of point-in-time database restore. |
| **Phase 4** · Data requests | Patients ask to see, correct or erase their data, or raise a grievance, on the booking website (or the desk logs it); each gets a reference and a due date. The grievance officer works them in the PMS; released data is viewable and printable by the patient for 30 days; corrections are logged field by field; an alarm fires when one goes overdue. |
| **Phase 4** · Reports | For supervisors and admins, counts and rates only: inbound calls, answer and abandon rates, average wait, share answered within 30 seconds against an 80% target, callbacks closed within 4 hours, message delivery and read rates by template and channel, and bookings by source, with a daily calls chart. |
| **Phase 4** · Message templates | Maker-checker: an admin drafts a version using only system-filled values (checked for clinical words and sensitive department names), an auditor approves or sends it back, and the admin turns it on with the Meta template name or DLT ID once the provider approves. Wording is fixed once in review (enforced in the database); one version in use per template, channel and language. |
| **Phase 4** · Sending by hand | From the patient record: an approved template the role may send, on the channels that phone agreed to, previewed, then sent and audited; no repeat to the same phone within 10 minutes. Front desk and supervisors tell everyone still to be seen in a doctor's session that the doctor is running late (own department only, once per 20 minutes per session). |
| **Phase 4** · Follow-up | Patients agree separately, per channel, to one message 3 days after a visit (booking website, My bookings or staff). Sent at 11:00 IST only if the visit was marked attended and consent still holds; doctors can also send it by hand. |
| **Phase 2** · Break-glass | Records of patients seen in sensitive departments are restricted (except to that department's doctors); opening one needs a reason and a fresh sign-in, lasts 30 minutes, alerts the privacy officer at once, tags every view in the audit log, and is reviewed by the auditor afterwards. |
| **Hardening** | TLS between the app and PostgreSQL with a per-environment CA (`verify-full`; unencrypted connections refused); request logs without query strings; sign-in codes for Indian mobiles only, 10 a day per phone with an alarm; a Content-Security-Policy on both sites, with fonts served from the site (no Google requests); shared-phone call recordings need break-glass for any restricted patient on the phone; the privacy officer is alerted when an admin gives an account a sensitive department's records; a daily retention job deletes sign-in code records and raw provider webhooks after 30 days and expires call recordings after 180 days (S3 deletes the audio in Mumbai and Hyderabad), and old backups no longer pile up in Hyderabad. |

## Repository layout

```
backend/            Python 3.12 · FastAPI api, SQS worker, Alembic migrations, tests
  src/mmpms/api/        HTTP routes: /public (booking site), /api (PMS), /webhooks, /dev
  src/mmpms/services/   booking, OTP, consent, reminders, messaging, audit export
  src/mmpms/providers/  WhatsApp, SMS and call adapters (mocks, Meta WhatsApp Cloud API, Exotel)
  migrations/sql/       the schema, as plain SQL
frontend/
  booking-web/      patient booking website (React + Vite)
  pms-web/          staff PMS (React + Vite)
infra/
  terraform/        modules/platform + envs/staging, envs/production and envs/dr (Hyderabad)
  database/         PostgreSQL + Patroni + pgBackRest image
.github/workflows/  CI and deployment
docs/               system flows (PDF) and runbooks: disaster recovery, incidents,
                    break-glass review, provider onboarding, data requests, message templates
```

## Run it locally

Needs Docker, Python 3.12 and Node 22.

```powershell
docker compose up -d
```

This starts PostgreSQL on port 55432, an SQS stand-in (ElasticMQ) on 9324 and an S3 stand-in on 9090.

Backend (in `backend/`):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
copy .env.example .env
.venv\Scripts\alembic upgrade head
.venv\Scripts\python -m mmpms.seed
.venv\Scripts\uvicorn mmpms.api.main:app --reload --no-access-log
```

In two more terminals, the worker and the local scheduler (EventBridge's stand-in):

```powershell
.venv\Scripts\python -m mmpms.worker.main
```

```powershell
.venv\Scripts\python -m mmpms.worker.local_scheduler
```

Frontends (each in its own terminal):

```powershell
cd frontend\booking-web; npm install; npm run dev
```

```powershell
cd frontend\pms-web; npm install; npm run dev
```

- Booking website: http://localhost:5173. In development the OTP is shown on screen.
- PMS: http://localhost:5174. Pick a seeded staff member to sign in.
- API docs: http://localhost:8000/docs
- A step-by-step checklist for trying everything by hand: [docs/local-testing.md](docs/local-testing.md).
- What the mock providers "sent": http://localhost:8000/dev/outbox
- Simulate a provider webhook: `POST /dev/simulate/whatsapp` with `{"events": [...]}` (format in `providers/mock.py`).
  Numbers ending in `0000` behave as "not on WhatsApp", to try the SMS fallback.
- Simulate a phone call (format in `providers/telephony.py`): sign in to the PMS as Aarti Agent and go
  available, then
  `POST /webhooks/telephony/incoming?token=dev-telephony-webhook-token` with
  `{"events": [{"id": "e1", "kind": "incoming", "call_id": "c1", "from": "+919876543210"}]}` and the same to
  `/agent` with `"kind": "answered", "agent_phone": "+919800000002"`. The screen pop appears in the PMS.

## Tests

```powershell
cd backend; .venv\Scripts\python -m pytest
```

CI also fails on any known vulnerability in Python dependencies (`pip-audit`) or a high-severity one
in npm dependencies (`npm audit`); both were clean when this was written.

Python dependencies are locked with hashes: the production image installs `backend/requirements.lock`
and CI `backend/requirements-dev.lock`, so a build never picks up a version nobody chose. The locks
are resolved for Linux (the image and CI); on Windows, develop with `pip install -e ".[dev]"` as
above. To update, after changing `pyproject.toml`, regenerate both in the image's own Python:

```powershell
docker run --rm -v ${PWD}/backend:/src -w /src python:3.12-slim sh -c "pip install -q pip-tools==7.7.0 && pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url -o requirements.lock pyproject.toml && pip-compile --quiet --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url --extra dev -o requirements-dev.lock pyproject.toml"
```

Prefer versions released at least two weeks earlier (hold newer ones back with `-P name==version`),
unless a newer one fixes a known vulnerability; then run `pip-audit` on both locks.

The tests use the real PostgreSQL from `docker compose` (database `mmpms_test`), with a fixed
clock, in-memory queue and mock providers. They cover booking and double-booking, OTP limits,
shared phones, reminder timing, WhatsApp-to-SMS fallback, button replies, STOP, webhook
signatures and de-duplication, roles, the append-only audit log, the hash chain and tamper
detection, and the export never skipping a slow transaction.

## Database cluster check

`infra/database/local-cluster` runs the production database layout locally (three etcd members,
two PostgreSQL + Patroni nodes, pgBackRest) and checks migrations, the app role's limits,
failover with no lost commits, the old primary rejoining, and backups. `check_restore.py` then
rehearses the Hyderabad recovery: the cluster is lost and a new one is rebuilt from the backups.

```powershell
cd infra\database; docker build -t mmpms-database:local .
```

```powershell
cd infra\database\local-cluster; docker compose up -d
```

```powershell
cd backend; .venv\Scripts\python ..\infra\database\local-cluster\check_cluster.py
```

```powershell
cd backend; .venv\Scripts\python ..\infra\database\local-cluster\check_restore.py
```

## Deploying

1. Create a Terraform state bucket, an ACM certificate for the three hostnames, and ECR
   repositories `mmpms-backend`, `mmpms-web` and `mmpms-database`.
2. In `infra/terraform/envs/staging`, copy `staging.tfvars.example` to `staging.tfvars`, set the
   state bucket in `main.tf`, then `terraform init` and `terraform apply -var-file=staging.tfvars`.
3. Point the hostnames at the `load_balancer_dns` output. Confirm the alarm email subscription.
4. Set the GitHub environment variables listed at the top of `.github/workflows/deploy.yml`.
   `AWS_DEPLOY_ROLE_ARN` is an IAM role you create for GitHub's OIDC provider
   (`token.actions.githubusercontent.com`). Its trust policy must require `aud` =
   `sts.amazonaws.com` and pin `sub` to this repository's two environments, for example
   `repo:<org>/<repo>:environment:staging` and `repo:<org>/<repo>:environment:production`. Never
   use a wildcard such as `repo:<org>/*`: anyone who can run a workflow in a matching repository or
   branch could then deploy. Give production approval rules in GitHub's environment settings.
   The images are built on GitHub's ARM runners (`ubuntu-24.04-arm`); if your GitHub plan doesn't
   offer them for this repository, the build job waits for a runner and never starts.
5. Run the deploy: Actions → **Deploy** → Run workflow (or push to `main`). It builds the images,
   runs the database migrations and rolls out the api, worker and web.
6. Once, set up the new database with the bootstrap, run as a one-off of the migrate task:

   ```powershell
   aws ecs run-task --cluster <cluster> --task-definition <cluster>-migrate --launch-type EC2 --overrides '{"containerOverrides":[{"name":"migrate","command":["python","-m","mmpms.tools.bootstrap","--admin-email","<admin email>","--admin-name","<admin full name>"]}]}'
   ```

   It adds the hospital's branch (named from `MMPMS_HOSPITAL_NAME`), the system message templates
   (with placeholder provider IDs, replaced in step 7) and the first admin, whom Cognito emails a
   temporary password. Running it again changes nothing. The admin then adds departments,
   doctors, their hours and all other staff in the PMS (Admin and Staff). Never run `mmpms.seed`
   outside development: it refuses, because its sample doctors would appear on the booking site.
7. When provider accounts exist, put their credentials into the `<name>/providers` secret and set
   `MMPMS_WHATSAPP_PROVIDER=meta` and `MMPMS_SMS_PROVIDER=exotel` (with `MMPMS_EXOTEL_SMS_SENDER`
   and `MMPMS_SMS_DLT_ENTITY_ID`). Register every template with Meta and on DLT and replace the
   `DLT-PLACEHOLDER-*` IDs through PMS → Message templates; see
   [docs/runbooks/message-templates.md](docs/runbooks/message-templates.md).
8. Exotel, WhatsApp and DLT: follow [docs/runbooks/provider-onboarding.md](docs/runbooks/provider-onboarding.md).
   In short, for Exotel: in `app_settings` set `MMPMS_TELEPHONY_PROVIDER=exotel`, `MMPMS_EXOTEL_SID`,
   `MMPMS_EXOTEL_CALLER_ID` (the ExoPhone) and `MMPMS_RECORDING_URL_PREFIXES` (where Exotel serves
   recordings). In the Exotel flow, add Passthru applets calling
   `https://<api host>/webhooks/telephony/incoming` (before the menu) and `/completed` (after the
   Connect applet), and put `/agent` in the Connect applet's popup URL, each with
   `?token=<MMPMS_TELEPHONY_WEBHOOK_TOKEN from the app secret>`; ask Exotel to enable Answered
   and Terminal popup events. Route key 9 straight to the
   emergency department inside Exotel, and make both Passthru branches continue the call, so
   nothing depends on our servers. Set Exotel's recording retention to the minimum. Once Exotel
   confirms its IP ranges, set `telephony_webhook_cidrs` so the WAF only accepts its requests.
9. Give each agent a `phone` and their Exotel user ID (PMS Staff → Edit), and doctors in
   sensitive departments their `department_id`.

The app reaches PostgreSQL over TLS only (`sslmode=verify-full`), trusting a private CA that
Terraform makes for each environment; the database refuses unencrypted connections from the VPC.
The server certificate lasts 5 years; `database.tf` says how to renew it.

Before production holds real data: run a failover drill and a point-in-time restore in staging,
and remember that Object Lock is in COMPLIANCE mode in production, so retention can't be shortened
once set. The database volumes have `prevent_destroy`, so no plan can delete or replace them; to
tear down a staging environment on purpose, turn it off in `database.tf` for that run only.

## Settings waiting for the client

| Setting | Default | Variable |
|---|---|---|
| Message sending hours | 09:00–20:00 IST | `MMPMS_SEND_WINDOW_START`, `MMPMS_SEND_WINDOW_END` |
| Audit log retention | 365 days (minimum 180 for CERT-In) | `audit_retention_days` in Terraform |
| Call recording retention | 180 days, then deleted in Mumbai and Hyderabad (over 90: grievances must be answered within 90 days) | `recording_retention_days` in Terraform (sets the app's `MMPMS_RECORDING_RETENTION_DAYS` too) |
| Sign-in code records (phone, IP) | Deleted after 30 days | `MMPMS_OTP_RETENTION_DAYS` |
| Raw provider webhooks (phone numbers, patients' WhatsApp text) | Deleted 30 days after they're handled | `MMPMS_WEBHOOK_RETENTION_DAYS` |
| Database backups in Hyderabad | Deleted after 60 days (Mumbai keeps 35 days of restore points) | `backups-retention` rule in `storage.tf` |
| Who may play call recordings | Supervisors: all; agents: their own calls for 7 days | `PLAY_RECORDINGS` in `backend/src/mmpms/roles.py`, `MMPMS_AGENT_RECORDING_DAYS` |
| Which records need break-glass | Patients seen in a sensitive department | `backend/src/mmpms/services/access.py` |
| Reminder call retry | One retry after 30 minutes, then SMS | `MMPMS_VOICE_RETRY_MINUTES` |
| PMS idle sign-out | 15 minutes (10 for admins and auditors) | `IDLE_MINUTES` in `frontend/pms-web/src/App.tsx` |
| Online bookings one phone may hold | 4 upcoming | `MMPMS_ONLINE_BOOKINGS_PER_PHONE` |
| Who can get a sign-in code | Indian mobile numbers only (stops SMS fraud to premium numbers abroad) | `is_indian_mobile` in `backend/src/mmpms/phone.py` |
| Sign-in codes per phone | 3 in 10 minutes, 10 a day (the daily limit raises an alarm) | `MMPMS_OTP_MAX_REQUESTS_PER_10_MIN`, `MMPMS_OTP_MAX_REQUESTS_PER_DAY` |
| Call answer target | 80% of inbound calls answered within 30 seconds | `MMPMS_CALL_ANSWER_SLA_TARGET`, `MMPMS_CALL_ANSWER_SLA_SECONDS` |
| When an unanswered ring sets an agent to away | After the full ring time (match Exotel's Connect applet) | `MMPMS_AGENT_RING_SECONDS` (default 20) |
| Callback target | Call-list tasks closed within 4 hours | `MMPMS_CALLBACK_SLA_HOURS` |
| Data request reply target | 30 days (never over 90, the grievance limit in DPDP Rule 14(3)) | `MMPMS_DATA_REQUEST_DUE_DAYS` |
| Who decides data requests (grievance officer) | The AUDITOR role | `HANDLE_DATA_REQUESTS` in `backend/src/mmpms/roles.py` |
| How long released data stays viewable | 30 days | `MMPMS_DATA_ACCESS_DOWNLOAD_DAYS` |
| Who drafts and who approves templates | Admin drafts, auditor approves | `MANAGE_TEMPLATES`, `APPROVE_TEMPLATES` in `backend/src/mmpms/roles.py` |
| Who sends each template by hand | Confirmation and reminder: agents, front desk, supervisors. Follow-up: doctors, supervisors | Chosen per template version in PMS → Message templates |
| Who sends "doctor running late" notices | Front desk and supervisors (the spec's department coordinator); only their department's doctors if their account has one | `SEND_DELAY_NOTICES` in `backend/src/mmpms/roles.py` |
| Gap between delay notices to one session | 20 minutes | `MMPMS_DELAY_NOTICE_GAP_MINUTES` |
| Follow-up after a visit | 3 days after the visit at 11:00 IST, only with follow-up consent; none if the visit is marked attended after that day (0 turns it off) | `MMPMS_FOLLOW_UP_AFTER_DAYS` |
| Times in Hindi messages | 24-hour ("14:30 बजे"), no AM/PM | `format_time` in `services/templates.py` |
| Length of each SMS value | Cut to 30 characters, DLT's limit per `{#var#}`: keep `MMPMS_HOSPITAL_NAME` within it | `SMS_VALUE_MAX` in `services/templates.py` |
