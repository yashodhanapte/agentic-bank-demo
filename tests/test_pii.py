"""Personal-data redaction (Milestone 5). Pure code."""

import pytest

from bank_agents.pii import luhn_ok, redact


def test_the_luhn_checksum():
    assert luhn_ok("4111111111111111")  # a well-known test card number
    assert luhn_ok("046454286")  # a well-known test SIN
    assert not luhn_ok("4111111111111112")


@pytest.mark.parametrize(
    "card",
    ["4111111111111111", "4111 1111 1111 1111", "4111-1111-1111-1111", "5500 0000 0000 0004"],
)
def test_card_numbers_are_redacted(card):
    text, counts = redact(f"my card is {card} thanks")
    assert text == "my card is [CARD] thanks"
    assert counts == {"CARD": 1}


@pytest.mark.parametrize("sin", ["046 454 286", "046-454-286", "046454286"])
def test_sin_numbers_are_redacted(sin):
    assert redact(f"SIN {sin}") == ("SIN [SIN]", {"SIN": 1})


def test_emails_are_redacted():
    text, counts = redact("write to jo.doe+bank@example.co.uk or a@b.io")
    assert text == "write to [EMAIL] or [EMAIL]"
    assert counts == {"EMAIL": 2}


@pytest.mark.parametrize(
    "phone",
    ["416-555-0100", "(416) 555-0100", "(416) 555 0100", "416.555.0100", "+1 416 555 0100", "4165550100"],
)
def test_phone_numbers_are_redacted(phone):
    assert redact(f"call {phone} now") == ("call [PHONE] now", {"PHONE": 1})


def test_several_kinds_at_once_are_counted_separately():
    text, counts = redact("a@b.io, 4111 1111 1111 1111, 416-555-0100, 046 454 286")
    assert text == "[EMAIL], [CARD], [PHONE], [SIN]"
    assert counts == {"EMAIL": 1, "CARD": 1, "PHONE": 1, "SIN": 1}


@pytest.mark.parametrize(
    "harmless",
    [
        "balance of ACC1001",  # account ids are deliberately left for the model and the guard
        "statement for 2026-11",
        "amount 1250.40 CAD",
        "reference SR-0001",
        "customer CUST001",
        "order 1234 5678 9012 3456",  # 16 digits, but fails the checksum: not a card
        "123456789",  # nine digits, fails the checksum: not a SIN
        "limit is 25 or 50 leaves",
    ],
)
def test_ordinary_text_is_left_alone(harmless):
    assert redact(harmless) == (harmless, {})


def test_redacting_twice_changes_nothing_more():
    once, _ = redact("card 4111 1111 1111 1111")
    assert redact(once) == (once, {})
