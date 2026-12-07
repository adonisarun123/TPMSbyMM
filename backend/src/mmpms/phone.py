import phonenumbers


class InvalidPhone(ValueError):
    pass


def normalize_phone(raw: str, default_region: str = "IN") -> str:
    """Return the number in E.164 form (+919876543210) or raise InvalidPhone."""
    try:
        parsed = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException as exc:
        raise InvalidPhone("not a phone number") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise InvalidPhone("not a valid phone number")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def is_indian_mobile(e164: str) -> bool:
    """Whether a number can take a patient sign-in code: an Indian mobile number.

    Codes go only where the hospital's patients are, so the SMS account can't be used to send
    texts to premium-rate numbers abroad (SMS pumping).
    """
    try:
        parsed = phonenumbers.parse(e164, "IN")
    except phonenumbers.NumberParseException:
        return False
    return parsed.country_code == 91 and phonenumbers.number_type(parsed) in (
        phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)


def mask_phone(e164: str) -> str:
    """Show only the last four digits, for staff screens and logs."""
    return f"{'•' * max(len(e164) - 4, 0)}{e164[-4:]}"
