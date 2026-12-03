"""Personal-data redaction (Milestone 5). Applied BEFORE text reaches a model, a log or a store.

A third-party model should not receive data it does not need. Here, anything that looks like
an email address, a card number, a SIN (Canadian social insurance number) or a phone number
is replaced with a placeholder such as [CARD]. Only the KIND and COUNT are ever logged.

This is pattern matching, so it is a safety net and not a guarantee:
  * It cannot find things without a fixed shape, such as names or street addresses. A real
    system adds a trained detector (for example Microsoft Presidio) on top of patterns.
  * It is one-way. A tool that really needs the value (say, "update my phone number")
    would need a token vault that swaps the placeholder back, inside trusted code only.
  * Account IDs (ACC1234) are left alone on purpose: the model needs them to call tools,
    and the authorisation guard (auth.py) decides who may use them.
"""

import re

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_LONG_NUMBER = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")  # 13 to 19 digits
_NINE_DIGITS = re.compile(r"(?<![\w-])\d{3}[ -]?\d{3}[ -]?\d{3}(?![\w-])")
_PHONE = re.compile(r"(?<![\w-])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?![\w-])")


def luhn_ok(digits: str) -> bool:
    """The checksum used by card numbers and SINs. It rules out most random digit strings."""
    total = 0
    for position, char in enumerate(reversed(digits)):
        d = int(char)
        if position % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact(text: str) -> tuple:
    """Return (clean_text, counts), where counts is like {"CARD": 1, "EMAIL": 2}."""
    counts: dict = {}

    def replace_with(kind, check=None):
        def inner(match):
            if check is not None and not check(re.sub(r"\D", "", match.group())):
                return match.group()  # looked like one, but the checksum says no
            counts[kind] = counts.get(kind, 0) + 1
            return f"[{kind}]"

        return inner

    text = _EMAIL.sub(replace_with("EMAIL"), text)
    text = _LONG_NUMBER.sub(replace_with("CARD", lambda d: 13 <= len(d) <= 19 and luhn_ok(d)), text)
    text = _NINE_DIGITS.sub(replace_with("SIN", luhn_ok), text)
    text = _PHONE.sub(replace_with("PHONE"), text)
    return text, counts
