from functools import lru_cache

from mmpms.config import get_settings
from mmpms.providers.base import SmsProvider, WhatsAppProvider
from mmpms.providers.exotel_sms import ExotelSms
from mmpms.providers.meta_whatsapp import MetaWhatsApp
from mmpms.providers.mock import MockSms, MockWhatsApp
from mmpms.providers.telephony import ExotelTelephony, MockTelephony, TelephonyProvider


@lru_cache
def get_whatsapp() -> WhatsAppProvider:
    s = get_settings()
    if s.whatsapp_provider == "meta":
        return MetaWhatsApp(s.meta_phone_number_id, s.meta_access_token, s.whatsapp_webhook_secret,
                            s.meta_graph_version)
    return MockWhatsApp(s.whatsapp_webhook_secret)


@lru_cache
def get_sms() -> SmsProvider:
    s = get_settings()
    if s.sms_provider == "exotel":
        return ExotelSms(s.exotel_sid, s.exotel_api_key, s.exotel_api_token, s.exotel_subdomain, s.exotel_sms_sender,
                         s.sms_dlt_entity_id, s.sms_webhook_secret, s.public_api_url)
    return MockSms(s.sms_webhook_secret)


@lru_cache
def get_telephony() -> TelephonyProvider:
    s = get_settings()
    if s.telephony_provider == "exotel":
        return ExotelTelephony(s.exotel_sid, s.exotel_api_key, s.exotel_api_token, s.exotel_subdomain,
                               s.exotel_caller_id, s.telephony_webhook_token, s.exotel_reminder_flow_url,
                               s.exotel_users_host)
    return MockTelephony(webhook_token=s.telephony_webhook_token)
