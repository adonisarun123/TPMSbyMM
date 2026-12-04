# Disaster recovery

Targets (design targets, to be confirmed by drills):

| Failure | How it recovers | Data loss (RPO) | Time to recover (RTO) |
|---|---|---|---|
| One database server or availability zone | Automatic (Patroni) | None while both nodes were healthy | About a minute (37 s in the local drill) |
| Data damaged by a bug or mistake | Manual: restore to a copy as it was just before the damage, put rows back | None | Hours |
| Whole Mumbai region | Manual: rebuild in Hyderabad | Minutes (backup copying delay) | Several hours |

Backups: pgBackRest takes a full backup every Sunday and a differential backup every other
night, and archives every WAL segment at least every 60 seconds, to
`s3://<name>-data-<account>/pgbackrest`. It keeps everything needed to restore to **any second in
the last 35 days** (`repo1-retention-full-type=time`, `repo1-retention-full=35`). The bucket is
copied to `<name>-data-dr-<account>` in Hyderabad.

All commands below run through AWS Systems Manager Session Manager (no SSH keys exist):

```
aws ssm start-session --target <instance-id>
```

## 1. A database server or availability zone fails

Nothing to do in the moment: Patroni promotes the standby, new connections find it because the
app's connection string lists both servers with `target_session_attrs=read-write`, ECS restarts
tasks on the surviving app server, and the load balancer stops sending traffic to the lost zone.

Afterwards:

1. Check the cluster on any database node:
   `sudo docker exec patroni patronictl -c /etc/patroni/base.yml list`
   Expect one Leader and, once the failed node is back, one Sync Standby with lag 0.
2. If the old node came back but isn't streaming, reinitialise it from the leader:
   `sudo docker exec patroni patronictl -c /etc/patroni/base.yml reinit <cluster> <member>`
3. Check backups still run on the new leader: `sudo docker exec patroni pgbackrest --stanza=main check`.
4. Write a short incident note (see incident-response.md). This is not a reportable cyber incident
   unless it was caused by an attack.

## 2. Data damaged by a bug or a mistake

Never roll the live database back: that would also lose every good change since.

1. Find what changed and when, from the audit log (PMS: Audit log, or `audit_logs` in the
   database). Note the time just before the damage, in UTC.
2. Start a throwaway restore server (an EC2 instance from the database launch settings, or the
   `infra/database` image on any host with access to the backup bucket) and restore to that time:
   ```
   pgbackrest --stanza=main --type=time "--target=2026-12-07 04:59:00+00" \
     --target-action=promote --delta restore
   ```
3. On the restored copy, export only the affected rows. On the live database, compare and put
   them back in a transaction, with a second person checking the statements before commit.
4. Record what was repaired in the incident note. Destroy the restore server.

## 3. Losing the Mumbai region

This is a business decision (a named person decides) because it loses the last few minutes of
data and moves the service to another region.

Prepare in advance (before go-live):
- `infra/terraform/envs/dr` is the Hyderabad environment. Fill in `dr.tfvars` from production's
  `dr_copies` output, keep its Terraform state bucket in Hyderabad, an ACM certificate in
  `ap-south-2`, and replicate the ECR repositories to `ap-south-2` so the images are there.
- Staff sign-in: Cognito user pools are regional and are not copied. Either keep a standby pool in
  Hyderabad with the same staff, or accept that staff set up passwords and authenticator apps again.
- Turn on S3 Replication Time Control on the data bucket if the 15-minute copy delay must be
  guaranteed (it costs extra; without it copies usually arrive within minutes but with no promise).
- Register provider webhooks on hostnames you control, so failing over is a DNS change only.

On the day:
1. `terraform apply -var-file=dr.tfvars` in `envs/dr`. Its database nodes start with
   `RESTORE_FROM_BACKUP=true`: they restore the newest backup from the Hyderabad copy, replay every
   archived WAL file, reset passwords to the new environment's, and start a fresh backup chain.
   `infra/database/local-cluster/check_restore.py` rehearses exactly this locally.
2. Run migrations (there should be nothing to apply), then start the api, worker and web services.
   Audit batches keep being sealed into the Hyderabad copy of the audit archive, so the hash chain
   continues and the daily check still passes.
3. Re-link staff to the new sign-in pool: run the migrate task with the command
   `python -m mmpms.tools.sync_staff`. It finds or creates each active staff member's account in the
   Hyderabad Cognito pool, puts them in their role's group and records the new user ID. Staff then
   get an email with a temporary password and set up their authenticator app again, unless a
   standby pool was kept in step beforehand (running the same tool against it regularly does that).
4. Switch DNS for the api, booking and PMS hostnames to the Hyderabad load balancer.
5. Confirm with a test booking, a test WhatsApp message and a test call.
6. Scheduled reminders rebuild themselves from the database; SQS messages lost in Mumbai don't matter.

## Drills

| Drill | How often | How |
|---|---|---|
| Failover | Monthly, in staging | Stop the leader's Patroni container; confirm writes resume and no rows are lost. `infra/database/local-cluster/check_cluster.py` does the same locally. |
| Point-in-time restore | Quarterly | Section 2 into a throwaway server; compare row counts with the live database. |
| Region rebuild | Twice a year | Section 3 into a separate account or a test hostname. |

A backup that has never been restored can't be relied on.
