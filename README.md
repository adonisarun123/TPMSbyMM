# Hospital Omnichannel PMS, IVR and Notification Platform

Patient Management System (PMS) for hospital staff, an online booking website for patients, and
WhatsApp and SMS notifications, hosted on AWS Mumbai (`ap-south-1`) with disaster-recovery copies
in Hyderabad (`ap-south-2`). The system flows are in [docs/Omnichannel-PMS-System-Flows.pdf](docs/Omnichannel-PMS-System-Flows.pdf).

## Phase 1 (this branch)

| Area | What's built |
|---|---|
| Booking website | Department → doctor → slot → phone OTP → patient details and per-channel consent; "My bookings" to cancel and turn reminders on or off. English and Hindi. |
| PMS for staff | Appointments by day (confirm, cancel, reschedule), patient search, patient record with consent and timeline, staff booking, call list, WhatsApp inbox with 24-hour reply window, audit log viewer, staff list. Role-based menus. |
| Messaging | Booking confirmation and reminders (24 h and 2 h, pulled into 09:00–20:00 IST), WhatsApp first with SMS fallback after 15 minutes, button replies (confirm, reschedule), STOP/START, delivery statuses that only move forward, call list when nobody can be reached. |
| Consent | Append-only consent events per phone, channel and purpose; guardian consent for children; withdrawal from the website, WhatsApp or staff. |
| Audit | Every change and every view of patient data is logged in the same transaction; the log can't be edited; batches are sealed every 5 minutes into S3 Object Lock with a hash chain, and checked daily. |
| Infrastructure | Terraform for VPC, NAT instances, ALB + WAF, ECS on EC2 (Graviton), self-hosted PostgreSQL 16 with Patroni and pgBackRest, SQS, EventBridge Scheduler, S3 with replication to Hyderabad, KMS, Secrets Manager, Cognito (TOTP MFA), CloudTrail and alarms. |
| CI/CD | GitHub Actions: tests, builds and Terraform checks on every pull request; deploy to staging, then production after approval. |

Not in phase 1 (planned for phase 2): Exotel telephony (IVR, screen pop, click-to-call, agent
presence, recordings and playback), break-glass access, and the Valkey presence store.

## Repository layout

```
backend/            Python 3.12 · FastAPI api, SQS worker, Alembic migrations, tests
  src/mmpms/api/        HTTP routes: /public (booking site), /api (PMS), /webhooks, /dev
  src/mmpms/services/   booking, OTP, consent, reminders, messaging, audit export
  src/mmpms/providers/  WhatsApp and SMS adapters (mock + Meta WhatsApp Cloud API)
  migrations/sql/       the schema, as plain SQL
frontend/
  booking-web/      patient booking website (React + Vite)
  pms-web/          staff PMS (React + Vite)
infra/
  terraform/        modules/platform + envs/staging and envs/production
  database/         PostgreSQL + Patroni + pgBackRest image
.github/workflows/  CI and deployment
docs/               system flows (PDF)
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
.venv\Scripts\uvicorn mmpms.api.main:app --reload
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
- What the mock providers "sent": http://localhost:8000/dev/outbox
- Simulate a provider webhook: `POST /dev/simulate/whatsapp` with `{"events": [...]}` (format in `providers/mock.py`).
  Numbers ending in `0000` behave as "not on WhatsApp", to try the SMS fallback.

## Tests

```powershell
cd backend; .venv\Scripts\python -m pytest
```

The tests use the real PostgreSQL from `docker compose` (database `mmpms_test`), with a fixed
clock, in-memory queue and mock providers. They cover booking and double-booking, OTP limits,
shared phones, reminder timing, WhatsApp-to-SMS fallback, button replies, STOP, webhook
signatures and de-duplication, roles, the append-only audit log, the hash chain and tamper
detection, and the export never skipping a slow transaction.

## Database cluster check

`infra/database/local-cluster` runs the production database layout locally (three etcd members,
two PostgreSQL + Patroni nodes, pgBackRest) and checks migrations, the app role's limits,
failover with no lost commits, the old primary rejoining, and backups:

```powershell
cd infra\database; docker build -t mmpms-database:local .
```

```powershell
cd infra\database\local-cluster; docker compose up -d
```

```powershell
cd backend; .venv\Scripts\python ..\infra\database\local-cluster\check_cluster.py
```

## Deploying

1. Create a Terraform state bucket, an ACM certificate for the three hostnames, and ECR
   repositories `mmpms-backend`, `mmpms-web` and `mmpms-database`.
2. In `infra/terraform/envs/staging`, copy `staging.tfvars.example` to `staging.tfvars`, set the
   state bucket in `main.tf`, then `terraform init` and `terraform apply -var-file=staging.tfvars`.
3. Point the hostnames at the `load_balancer_dns` output. Confirm the alarm email subscription.
4. Create staff in Cognito and add each to one group (ADMIN, SUPERVISOR, AGENT, FRONT_DESK,
   DOCTOR, AUDITOR); add a matching `staff_users` row with `external_sub` set to their Cognito `sub`.
5. Set the GitHub environment variables listed at the top of `.github/workflows/deploy.yml`.
6. When provider accounts exist, put their secrets into the `<name>/app` secret and set
   `MMPMS_WHATSAPP_PROVIDER=meta`. Replace the `DLT-PLACEHOLDER-*` template IDs with the IDs
   issued on the DLT platform, and register the WhatsApp templates in `mmpms/seed.py` with Meta.

Before production holds real data: run a failover drill and a point-in-time restore in staging,
set `prevent_destroy = true` on the database volumes, and remember that Object Lock is in
COMPLIANCE mode in production, so retention can't be shortened once set.

## Settings waiting for the client

| Setting | Default | Variable |
|---|---|---|
| Message sending hours | 09:00–20:00 IST | `MMPMS_SEND_WINDOW_START`, `MMPMS_SEND_WINDOW_END` |
| Audit log retention | 365 days (minimum 180 for CERT-In) | `audit_retention_days` in Terraform |
| Who may play call recordings | decided in phase 2 | `backend/src/mmpms/roles.py` |
