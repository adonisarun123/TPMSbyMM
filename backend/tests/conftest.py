"""Tests run against a real PostgreSQL (docker compose up -d postgres), in the mmpms_test database."""

import os

os.environ.setdefault("MMPMS_DATABASE_URL", "postgresql+psycopg://mmpms:mmpms@localhost:55432/mmpms_test")
os.environ["MMPMS_ENV"] = "test"
os.environ["MMPMS_QUEUE_BACKEND"] = "memory"
os.environ["MMPMS_AUTH_MODE"] = "dev"
os.environ["MMPMS_WHATSAPP_PROVIDER"] = "mock"
os.environ["MMPMS_TELEPHONY_PROVIDER"] = "mock"
os.environ.setdefault("MMPMS_VALKEY_URL", "redis://localhost:56379/1")  # db 1: never the dev data in db 0

from collections.abc import Iterator  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from mmpms import timeutil  # noqa: E402
from mmpms.api.main import create_app  # noqa: E402
from mmpms.config import get_settings  # noqa: E402
from mmpms.db import get_engine, session_scope  # noqa: E402
from mmpms.infra import get_audit_store, get_queue, get_recording_store  # noqa: E402
from mmpms.models import StaffUser  # noqa: E402
from mmpms.providers import get_sms, get_whatsapp  # noqa: E402
from mmpms.providers.factory import get_telephony  # noqa: E402
from mmpms.seed import run as seed  # noqa: E402
from mmpms.services import presence  # noqa: E402
from mmpms.services.identity import get_identity  # noqa: E402
from mmpms.worker.handlers import dispatch  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
# A Monday morning. The seeded doctors work Monday to Saturday, 09:30-13:30.
MONDAY_10AM = datetime(2026, 12, 7, 10, 0, tzinfo=IST)
BACKEND = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    config.attributes["database_url"] = get_settings().database_url
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield


@pytest.fixture(autouse=True)
def clean_state(database: None) -> Iterator[None]:
    with get_engine().begin() as connection:
        # Replica mode skips the append-only triggers, which only the tests are allowed to bypass.
        connection.execute(text("SET session_replication_role = replica"))
        tables = connection.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )).scalars().all()
        connection.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
        connection.execute(text("SET session_replication_role = DEFAULT"))
    with session_scope() as session:
        seed(session)
    timeutil.clock.set(MONDAY_10AM)
    get_whatsapp().sent.clear()  # type: ignore[attr-defined]
    get_sms().sent.clear()  # type: ignore[attr-defined]
    get_queue().clear()  # type: ignore[attr-defined]
    get_audit_store().objects.clear()  # type: ignore[attr-defined]
    get_recording_store().objects.clear()  # type: ignore[attr-defined]
    telephony = get_telephony()
    telephony.connected.clear()  # type: ignore[attr-defined]
    telephony.availability.clear()  # type: ignore[attr-defined]
    telephony.deleted.clear()  # type: ignore[attr-defined]
    telephony.reminder_calls.clear()  # type: ignore[attr-defined]
    telephony.fail_downloads = False  # type: ignore[attr-defined]
    presence.valkey().flushdb()
    get_identity().actions.clear()  # type: ignore[attr-defined]
    yield
    timeutil.clock.set(None)


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


DEFAULT_STAFF = {"ADMIN": "admin", "SUPERVISOR": "supervisor", "AGENT": "agent", "FRONT_DESK": "desk",
                 "DOCTOR": "doctor", "AUDITOR": "auditor"}


def staff_headers(client: TestClient, role: str, email: str | None = None) -> dict[str, str]:
    """Sign in as the role's default seeded staff member, or as a specific email."""
    email = email or f"{DEFAULT_STAFF[role]}@mmpms.local"
    with session_scope() as session:
        member = session.scalars(select(StaffUser).where(StaffUser.role == role, StaffUser.email == email)).first()
        assert member is not None
        staff_id = str(member.id)
    token = client.post("/dev/login", json={"staff_id": staff_id}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def drain_queue() -> int:
    """Run everything the api queued, the way the worker would."""
    queue = get_queue()
    handled = 0
    while True:
        messages = queue.receive(max_messages=10)
        if not messages:
            return handled
        for message in messages:
            dispatch(message.body)
            handled += 1


def tick() -> None:
    dispatch({"type": "tick"})
