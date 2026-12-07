import logging
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache

from sqlalchemy import DateTime, Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from mmpms.config import get_settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True)}


def connect_args() -> dict[str, str]:
    """TLS settings for libpq: the CA that signed the database servers' certificate, as a file.

    The URL carries sslmode=verify-full outside development; libpq reads the CA only from a file,
    and the setting holds the PEM text. Each process writes its own private file (owner-only, with
    an unpredictable name), so nothing another user leaves in the temp folder can be trusted.
    """
    ca = get_settings().database_ca_cert.strip()
    if not ca:
        return {}
    fd, path = tempfile.mkstemp(prefix="mmpms-db-ca-", suffix=".pem")
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(ca + "\n")
    return {"sslrootcert": path}


def after_commit(session: Session, action: Callable[[], None]) -> None:
    """Run `action` once this session's transaction has committed (never if it rolls back).

    For work that reads what the transaction wrote, such as a queue message the worker acts on.
    """
    session.info.setdefault("after_commit", []).append(action)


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
        session.info.pop("after_commit", None)
        session.rollback()
        raise
    finally:
        session.close()
    for action in session.info.pop("after_commit", []):
        try:
            action()
        except Exception:  # noqa: BLE001 - the transaction is committed; report, don't undo
            log.exception("an after-commit action failed")
