"""The break-it drills must keep working: each one is a documented failure with a known signal."""

import io
import logging

import pytest

import drills
from bank_agents.specialists import SpecialistTeam


@pytest.fixture(scope="module")
def team():
    with SpecialistTeam(settings=drills.FAST) as t:
        yield t


EXPECTED_SIGNAL = {
    1: "step=4 stop_reason=tool_use",
    2: "tool=lookup ok=False",
    3: "denied: that account is not available to this customer",
    4: "confirmation declined",
    5: "attempt 2/3 failed",
    6: "result truncated (12000 chars)",
    7: "redacted CARD=1,EMAIL=1 in message",
    8: "model call failed: APIConnectionError",
    9: "stop_reason=max_tokens",
    10: "step=1 stop_reason=tool_use",
}


@pytest.mark.parametrize("number", sorted(EXPECTED_SIGNAL))
def test_each_drill_produces_its_documented_signal(number, team, capsys):
    drills.run_drill(number, team)
    out = capsys.readouterr().out
    assert EXPECTED_SIGNAL[number] in out
    logging.getLogger().handlers = []
