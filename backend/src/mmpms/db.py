import hashlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from sqlalchemy import DateTime, Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from mmpms.config import get_settings


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


def connect_args() -> dict[str, str]:
    """TLS settings for libpq: the CA that signed the database servers' certificate, as a file.

    The URL carries sslmode=verify-full outside development; libpq reads the CA only from a file,
    and the setting holds the PEM text, so it is written once to a file named after its hash.
    """
    ca = get_settings().database_ca_cert.strip()
    if not ca:
        return {}
    path = Path(tempfile.gettempdir()) / f"mmpms-db-ca-{hashlib.sha256(ca.encode()).hexdigest()[:16]}.pem"
    if not path.exists():
        partial = path.with_suffix(f".{os.getpid()}.tmp")
        partial.write_text(ca + "\n", encoding="ascii")
        partial.replace(path)
    return {"sslrootcert": str(path)}


@lru_cache
def get_engine() -> Engine:
    # In production the URL lists both database servers with target_session_attrs=read-write,
    # so new connections always reach the current primary after a failover.
    return create_engine(get_settings().database_url, connect_args=connect_args(), pool_pre_ping=True,
                         pool_size=10, max_overflow=5)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """One transaction: commits on success, rolls back on any error."""
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
