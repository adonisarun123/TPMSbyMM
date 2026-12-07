# PostgreSQL 16 + Patroni + pgBackRest, from the PostgreSQL project's own apt repository
# (already configured in the official postgres image). Built by CI for linux/arm64.
FROM postgres:16-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends patroni pgbackrest python3-etcd ca-certificates curl openssl \
 && rm -rf /var/lib/apt/lists/*

COPY patroni-base.yml /etc/patroni/base.yml
COPY entrypoint.sh post-bootstrap.sh backup-if-primary.sh restore-from-backup.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/entrypoint.sh /usr/local/bin/post-bootstrap.sh /usr/local/bin/backup-if-primary.sh \
    /usr/local/bin/restore-from-backup.sh \
 && mkdir -p /etc/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest \
 && chown -R postgres:postgres /etc/patroni /etc/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest

USER postgres
EXPOSE 5432 8008
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
