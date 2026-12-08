import pytest
from pydantic import ValidationError

from mmpms.config import Settings

STRONG = "x" * 40
TLS_URL = "postgresql+psycopg://app:pw@/mmpms?host=10.0.1.10:5432&host=10.0.2.10:5432&sslmode=verify-full"
CA = "-----BEGIN CERTIFICATE-----\nMIIB...\n-----END CERTIFICATE-----"


def _production(**overrides):
    values = dict(env="production", auth_mode="cognito", app_secret=STRONG, whatsapp_webhook_secret=STRONG,
                  sms_webhook_secret=STRONG, meta_verify_token=STRONG, telephony_webhook_token=STRONG,
                  whatsapp_provider="meta", telephony_provider="exotel", allow_mock_providers=True,
                  exotel_sid="hospital1", exotel_api_key="key", exotel_api_token="token",
                  hospital_name="Sunrise Hospital", hospital_phone="+918045671234",
                  database_url=TLS_URL, database_ca_cert=CA)
    values.update(overrides)
    return Settings(**values)


def test_public_placeholders_are_refused_outside_development():
    with pytest.raises(ValidationError, match="WHATSAPP_WEBHOOK_SECRET"):
        _production(whatsapp_webhook_secret="set-after-provider-signup")
    with pytest.raises(ValidationError, match="SMS_WEBHOOK_SECRET"):
        _production(sms_webhook_secret="short-secret")


def test_production_refuses_the_made_up_hospital_name_and_phone():
    with pytest.raises(ValidationError, match="MMPMS_HOSPITAL_NAME"):
        _production(hospital_name="City Hospital")
    with pytest.raises(ValidationError, match="MMPMS_HOSPITAL_PHONE"):
        _production(hospital_phone="+911234567890")
    assert Settings(env="staging", auth_mode="cognito", app_secret=STRONG, whatsapp_webhook_secret=STRONG,
                    sms_webhook_secret=STRONG, meta_verify_token=STRONG, telephony_webhook_token=STRONG,
                    database_url=TLS_URL, database_ca_cert=CA).hospital_name == "City Hospital"  # staging may


def test_production_needs_a_verified_tls_database_connection():
    with pytest.raises(ValidationError, match="verify-full"):
        _production(database_url=TLS_URL.replace("verify-full", "prefer"))
    with pytest.raises(ValidationError, match="MMPMS_DATABASE_CA_CERT"):
        _production(database_ca_cert="")
    assert _production().database_url == TLS_URL


def test_the_database_ca_is_written_to_a_private_file_per_process(monkeypatch):
    from pathlib import Path

    from mmpms import db

    monkeypatch.setattr(db, "get_settings", lambda: Settings(database_ca_cert=CA))
    first, second = db.connect_args()["sslrootcert"], db.connect_args()["sslrootcert"]
    try:
        assert first != second  # unpredictable names: nothing already in the temp folder is trusted
        assert Path(first).read_text(encoding="ascii").strip() == CA
    finally:
        Path(first).unlink()
        Path(second).unlink()


def test_production_refuses_mock_providers_unless_allowed():
    with pytest.raises(ValidationError, match="mock providers"):
        _production(allow_mock_providers=False)  # SMS has only a mock until a gateway is chosen
    assert _production(allow_mock_providers=True).env == "production"
