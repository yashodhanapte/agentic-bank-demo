"""Boundary checks on the customer's message (Milestone 5). Pure code."""

import pytest

from bank_agents.errors import AgentError, InputRejected
from bank_agents.input_checks import check_user_message

LIMIT = 1000


def test_a_normal_message_passes_unchanged():
    assert check_user_message("What is my balance?", LIMIT) == "What is my balance?"


def test_surrounding_spaces_are_trimmed_and_newlines_and_tabs_are_kept():
    assert check_user_message("  line one\n\tline two  ", LIMIT) == "line one\n\tline two"


@pytest.mark.parametrize("bad", ["", "   ", "\n\t "])
def test_empty_messages_are_rejected(bad):
    with pytest.raises(InputRejected, match="empty"):
        check_user_message(bad, LIMIT)


@pytest.mark.parametrize("bad", [None, 42, ["balance"], b"balance"])
def test_non_text_is_rejected(bad):
    with pytest.raises(InputRejected, match="must be text"):
        check_user_message(bad, LIMIT)


def test_the_length_limit_is_inclusive_and_the_message_names_only_the_limit():
    assert check_user_message("x" * LIMIT, LIMIT) == "x" * LIMIT
    with pytest.raises(InputRejected) as info:
        check_user_message("secret" * 500, LIMIT)
    assert "1000" in str(info.value)
    assert "secret" not in str(info.value)


@pytest.mark.parametrize("bad", ["hello\x00world", "bell\x07", "esc\x1b[31m"])
def test_control_characters_are_rejected(bad):
    with pytest.raises(InputRejected, match="unsupported characters"):
        check_user_message(bad, LIMIT)


def test_invisible_formatting_characters_are_removed():
    # zero-width space, zero-width joiner, right-to-left override: all invisible in a log
    assert check_user_message("bal​ance‍ of ‮ACC1001", LIMIT) == "balance of ACC1001"


def test_a_message_of_only_invisible_characters_counts_as_empty():
    with pytest.raises(InputRejected, match="empty"):
        check_user_message("​‍", LIMIT)


def test_rejections_never_repeat_the_input():
    with pytest.raises(InputRejected) as info:
        check_user_message("ACC1001\x00", LIMIT)
    assert "ACC1001" not in str(info.value)


def test_input_rejected_is_an_agent_error():
    assert issubclass(InputRejected, AgentError)
