"""Milestone 3 tests: each specialist sees only its own server's tools.

Real MCP server subprocesses, fake model. Offline and free.
"""

import json
import logging

import pytest

from bank_agents.config import Settings
from bank_agents.specialists import SPECIALISTS, SpecialistTeam
from helpers import FakeClient, reply, text, tool_use

EXPECTED = {
    "accounts": {"get_balance"},
    "transactions": {"get_transactions", "get_statement"},
    "service": {"change_address", "request_chequebook", "update_kyc"},
}


@pytest.fixture(scope="module")
def team():
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as t:
        yield t


def names_of(tools):
    return {t.name for t in tools}


def test_the_team_has_three_specialists(team):
    assert team.names == ["accounts", "transactions", "service"]
    assert set(SPECIALISTS) == set(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_specialist_has_only_its_own_tools(team, name):
    assert names_of(team.tools_for(name)) == EXPECTED[name]
    assert set(team.agent(name).tools) == EXPECTED[name]


def test_no_tool_belongs_to_two_specialists(team):
    all_names = [t.name for n in team.names for t in team.tools_for(n)]
    assert len(all_names) == len(set(all_names)) == 6


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_model_is_only_shown_its_own_tools_and_prompt(team, name):
    client = FakeClient([reply([text("ok")])])
    team.agent(name, client=client).run("hello")
    sent = client.calls[0]
    assert {t["name"] for t in sent["tools"]} == EXPECTED[name]
    assert sent["system"] == SPECIALISTS[name].system_prompt


def test_a_specialist_sends_fewer_tool_descriptions_than_a_do_everything_agent(team):
    def size(tools):
        return len(json.dumps([t.to_api() for t in tools]))

    everything = [t for n in team.names for t in team.tools_for(n)]
    for name in team.names:
        assert size(team.tools_for(name)) < size(everything)


def test_a_tool_from_another_specialist_is_refused_in_code(team):
    # The accounts agent is tricked or confused into asking for a SERVICE tool.
    client = FakeClient(
        [
            reply(
                [tool_use("t1", "request_chequebook", account_id="ACC1001", leaves=25)],
                stop="tool_use",
            ),
            reply([text("I can't do that here.")]),
        ]
    )
    result = team.agent("accounts", client=client).run("order me a chequebook")
    tool_result = result.messages[2]["content"][0]
    assert tool_result["is_error"] is True
    assert tool_result["content"] == "Unknown tool."


def test_accounts_agent_end_to_end(team):
    client = FakeClient(
        [
            reply([tool_use("t1", "get_balance", account_id="ACC1001")], stop="tool_use"),
            reply([text("Your balance is 1250.40 CAD.")]),
        ]
    )
    result = team.agent("accounts", client=client).run("balance of ACC1001?")
    assert "1250.40" in result.messages[2]["content"][0]["content"]
    assert result.tools_called == ["get_balance"]


def test_transactions_agent_end_to_end(team):
    client = FakeClient(
        [
            reply(
                [tool_use("t1", "get_statement", account_id="ACC1001", month="2026-11")],
                stop="tool_use",
            ),
            reply([text("Here is your statement.")]),
        ]
    )
    result = team.agent("transactions", client=client).run("November statement?")
    assert "-1637.50" in result.messages[2]["content"][0]["content"]


def test_service_agent_end_to_end(team):
    client = FakeClient(
        [
            reply(
                [tool_use("t1", "request_chequebook", account_id="ACC1001", leaves=25)],
                stop="tool_use",
            ),
            reply([text("Done.")]),
        ]
    )
    result = team.agent("service", client=client).run("25 leaf chequebook for ACC1001")
    tool_result = result.messages[2]["content"][0]
    assert tool_result["is_error"] is False
    assert result.tools_called == ["request_chequebook"]


def test_log_lines_carry_the_specialists_name(team, caplog):
    with caplog.at_level(logging.INFO, logger="bank_agents.agent"):
        for name in ("accounts", "service"):
            client = FakeClient([reply([text("hi")])])
            team.agent(name, client=client).run("hello")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "agent=accounts-agent" in logged
    assert "agent=service-agent" in logged


def test_a_team_can_start_only_what_it_needs():
    with SpecialistTeam("accounts", settings=Settings(tool_retry_delay=0)) as small:
        assert small.names == ["accounts"]
        assert names_of(small.tools_for("accounts")) == {"get_balance"}
        with pytest.raises(ValueError):
            small.tools_for("service")
        with pytest.raises(ValueError):
            small.agent("service")


def test_unknown_specialist_is_rejected_before_anything_starts():
    with pytest.raises(ValueError):
        SpecialistTeam("accounts", "loans")
