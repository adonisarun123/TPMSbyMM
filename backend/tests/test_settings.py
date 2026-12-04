import pytest
from pydantic import ValidationError

from mmpms.config import Settings

STRONG = "x" * 40


def _production(**overrides):
    values = dict(env="production", auth_mode="cognito", app_secret=STRONG, whatsapp_webhook_secret=STRONG,
                  sms_webhook_secret=STRONG, meta_verify_token=STRONG, telephony_webhook_token=STRONG,
                  whatsapp_provider="meta", telephony_provider="exotel", allow_mock_providers=True)
    values.update(overrides)
    return Settings(**values)


def test_public_placeholders_are_refused_outside_development():
    with pytest.raises(ValidationError, match="WHATSAPP_WEBHOOK_SECRET"):
        _production(whatsapp_webhook_secret="set-after-provider-signup")
    with pytest.raises(ValidationError, match="SMS_WEBHOOK_SECRET"):
        _production(sms_webhook_secret="short-secret")


def test_production_refuses_mock_providers_unless_allowed():
    with pytest.raises(ValidationError, match="mock providers"):
        _production(allow_mock_providers=False)  # SMS has only a mock until a gateway is chosen
    assert _production(allow_mock_providers=True).env == "production"
