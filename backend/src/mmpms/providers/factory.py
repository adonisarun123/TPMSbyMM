from functools import lru_cache

from mmpms.config import get_settings
from mmpms.providers.base import SmsProvider, WhatsAppProvider
from mmpms.providers.meta_whatsapp import MetaWhatsApp
from mmpms.providers.mock import MockSms, MockWhatsApp


@lru_cache
def get_whatsapp() -> WhatsAppProvider:
    s = get_settings()
    if s.whatsapp_provider == "meta":
        return MetaWhatsApp(s.meta_phone_number_id, s.meta_access_token, s.whatsapp_webhook_secret,
                            s.meta_graph_version)
    return MockWhatsApp(s.whatsapp_webhook_secret)


@lru_cache
def get_sms() -> SmsProvider:
    # Only the mock exists until the SMS gateway is chosen; add its adapter here.
    return MockSms(get_settings().sms_webhook_secret)
