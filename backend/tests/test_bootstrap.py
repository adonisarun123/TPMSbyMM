"""A new environment: the bootstrap gives an empty database just enough to start, and nothing made up."""

import pytest
from sqlalchemy import func, select, text

from mmpms.db import get_engine, session_scope
from mmpms.models import Branch, Department, Doctor, MessageTemplate, StaffUser
from mmpms.seed import TEMPLATES
from mmpms.services.identity import get_identity
from mmpms.tools import bootstrap
from tests.conftest import staff_headers


def _empty_database() -> None:
    with get_engine().begin() as connection:
        connection.execute(text("SET session_replication_role = replica"))
        tables = connection.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        )).scalars().all()
        connection.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
        connection.execute(text("SET session_replication_role = DEFAULT"))


def _count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


def test_a_new_environment_gets_its_branch_templates_and_first_admin_and_nothing_else(client):
    _empty_database()
    with session_scope() as session:
        done = bootstrap.run(session, " Admin@Hospital.in ", "Anita Sharma")
    assert any("first admin" in line for line in done)
    with session_scope() as session:
        assert session.scalars(select(Branch.name)).all() == ["City Hospital"]  # MMPMS_HOSPITAL_NAME
        [admin] = session.scalars(select(StaffUser)).all()
        assert (admin.email, admin.role, admin.is_active) == ("admin@hospital.in", "ADMIN", True)
        assert session.scalar(select(func.count()).select_from(MessageTemplate).where(
            MessageTemplate.status == "active")) == len(TEMPLATES)
    assert ("create", "admin@hospital.in") in get_identity().actions  # type: ignore[attr-defined]
    assert _count(Department) == 0 and _count(Doctor) == 0  # no sample data: the admin enters the real ones

    # The admin can sign in and start setting up; the booking site can already send sign-in codes.
    admin = staff_headers(client, "ADMIN", email="admin@hospital.in")
    created = client.post("/api/admin/departments", headers=admin, json={"name": "General Medicine"})
    assert created.status_code == 201, created.text
    assert client.post("/public/otp", json={"phone": "+919876543210"}).status_code == 200

    # Running it again changes nothing.
    with session_scope() as session:
        again = bootstrap.run(session, "someone.else@hospital.in", "Someone Else")
    assert any("an admin already exists" in line for line in again)
    assert (_count(StaffUser), _count(Branch), _count(MessageTemplate)) == (1, 1, len(TEMPLATES))


def test_the_sample_seed_refuses_to_run_outside_development(monkeypatch):
    from mmpms import seed
    from mmpms.config import Settings

    monkeypatch.setattr(seed, "get_settings", lambda: Settings(env="dev").model_copy(update={"env": "staging"}))
    with pytest.raises(SystemExit, match="bootstrap"):
        seed.main()
