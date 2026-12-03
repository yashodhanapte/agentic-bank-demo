"""Milestone 4 tests: the coordinator, with authorisation, over real MCP servers.

The model is faked (scripted replies in the order the calls happen), so these are offline
and free. Each scripted conversation is: coordinator asks a specialist, the specialist uses
its tool, the specialist answers, the coordinator answers.
"""

import pytest

from bank_agents.auth import mock_login
from bank_agents.config import Settings
from bank_agents.coordinator import BankAssistant
from bank_agents.specialists import SpecialistTeam
from helpers import FakeClient, reply, text, tool_use


@pytest.fixture(scope="module")
def team():
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as t:
        yield t


def routed(specialist, tool_name, tool_inputs, final="Done."):
    """Replies for: coordinator -> specialist -> tool -> specialist answer -> coordinator answer."""
    return [
        reply([tool_use("c1", f"ask_{specialist}_agent", question="the customer's request")],
              stop="tool_use"),
        reply([tool_use("s1", tool_name, **tool_inputs)], stop="tool_use"),
        reply([text("specialist answer")]),
        reply([text(final)]),
    ]


def assistant(team, client, customer="CUST001", confirm=None):
    return BankAssistant(team, mock_login(customer, confirm=confirm), client=client)


def specialist_tool_result(reply_):
    return reply_.specialists[0].messages[2]["content"][0]


# ---- wiring ----------------------------------------------------------------------
def test_the_coordinator_only_has_the_three_specialists_as_tools(team):
    a = assistant(team, FakeClient([]))
    assert set(a.coordinator.tools) == {
        "ask_accounts_agent", "ask_transactions_agent", "ask_service_agent",
    }


def test_the_coordinator_cannot_call_an_mcp_tool_directly(team):
    client = FakeClient([
        reply([tool_use("c1", "get_balance", account_id="ACC1001")], stop="tool_use"),
        reply([text("I cannot do that myself.")]),
    ])
    r = assistant(team, client).ask("balance?")
    assert r.coordinator.messages[2]["content"][0]["content"] == "Unknown tool."
    assert r.specialists == []


def test_a_team_with_one_specialist_gives_the_coordinator_one_tool():
    with SpecialistTeam("accounts", settings=Settings(tool_retry_delay=0)) as small:
        a = BankAssistant(small, mock_login("CUST001"), client=FakeClient([]))
        assert set(a.coordinator.tools) == {"ask_accounts_agent"}


def test_prompts_say_who_is_signed_in_and_nothing_about_other_customers(team):
    client = FakeClient(routed("accounts", "get_balance", {"account_id": "ACC1001"}))
    assistant(team, client).ask("balance of ACC1001?")
    coordinator_prompt, specialist_prompt = client.calls[0]["system"], client.calls[1]["system"]
    for prompt in (coordinator_prompt, specialist_prompt):
        assert "CUST001" in prompt and "ACC1001" in prompt and "ACC1002" in prompt
        assert "ACC2001" not in prompt and "CUST002" not in prompt
    assert "Your area: account balances" in specialist_prompt
    assert "front desk" in coordinator_prompt


# ---- routing ---------------------------------------------------------------------
def test_a_balance_question_goes_coordinator_to_accounts_to_server(team):
    client = FakeClient(routed("accounts", "get_balance", {"account_id": "ACC1001"}, "1250.40 CAD"))
    r = assistant(team, client).ask("What is my chequing balance?")
    assert r.answer == "1250.40 CAD"
    assert r.coordinator.tools_called == ["ask_accounts_agent"]
    assert r.specialists_used == ["accounts-agent"]
    assert r.specialists[0].tools_called == ["get_balance"]
    assert "1250.40" in specialist_tool_result(r)["content"]
    # the specialist's final answer is what the coordinator received as its tool result
    assert r.coordinator.messages[2]["content"][0]["content"] == "specialist answer"


def test_a_statement_question_goes_to_transactions(team):
    client = FakeClient(routed(
        "transactions", "get_statement", {"account_id": "ACC1001", "month": "2026-11"}
    ))
    r = assistant(team, client).ask("November statement for ACC1001")
    assert r.specialists_used == ["transactions-agent"]
    assert "-1637.50" in specialist_tool_result(r)["content"]


def test_token_totals_include_the_specialists(team):
    client = FakeClient(routed("accounts", "get_balance", {"account_id": "ACC1001"}))
    r = assistant(team, client).ask("balance?")
    assert (r.input_tokens, r.output_tokens) == (40, 20)  # 4 model calls of 10 in / 5 out


def test_an_overlong_question_is_stopped_before_any_specialist_runs(team):
    client = FakeClient([
        reply([tool_use("c1", "ask_accounts_agent", question="x" * 600)], stop="tool_use"),
        reply([text("sorry")]),
    ])
    r = assistant(team, client).ask("hi")
    assert r.coordinator.messages[2]["content"][0]["content"].startswith("Invalid input")
    assert r.specialists == []


# ---- authorisation ---------------------------------------------------------------
def test_a_customer_cannot_read_someone_elses_account(team):
    client = FakeClient(routed("accounts", "get_balance", {"account_id": "ACC1001"}))
    r = assistant(team, client, customer="CUST002").ask("balance of ACC1001?")
    result = specialist_tool_result(r)
    assert result["is_error"] is True
    assert result["content"] == "Not permitted: that account is not available to this customer"
    assert "1250.40" not in str(r.specialists[0].messages)  # the data never came back


def test_a_customer_can_still_read_their_own_account_after_a_refusal(team):
    client = FakeClient(routed("accounts", "get_balance", {"account_id": "ACC2001"}))
    r = assistant(team, client, customer="CUST002").ask("balance?")
    assert "87.15" in specialist_tool_result(r)["content"]


# ---- confirmation ----------------------------------------------------------------
def test_a_change_goes_ahead_only_after_the_customer_confirms(team):
    asked = []
    client = FakeClient(routed(
        "service", "request_chequebook", {"account_id": "ACC1001", "leaves": 25}
    ))
    r = assistant(team, client, confirm=lambda t: asked.append(t) or True).ask("chequebook please")
    assert asked == ["Order a 25-leaf chequebook for account ACC1001"]
    result = specialist_tool_result(r)
    assert result["is_error"] is False
    assert "submitted" in result["content"] and "SR-" in result["content"]


def test_declining_means_nothing_is_submitted(team):
    client = FakeClient(routed(
        "service", "request_chequebook", {"account_id": "ACC1001", "leaves": 25}
    ))
    r = assistant(team, client, confirm=lambda t: False).ask("chequebook please")
    result = specialist_tool_result(r)
    assert result["is_error"] is True
    assert result["content"] == "Not permitted: the customer did not confirm this action"
    assert "SR-" not in result["content"]


def test_with_no_confirmation_channel_changes_are_refused_by_default(team):
    client = FakeClient(routed("service", "update_kyc", {"customer_id": "CUST001", "document_type": "passport"}))
    r = assistant(team, client).ask("update my kyc")  # no confirm callback given
    assert specialist_tool_result(r)["is_error"] is True


def test_the_customer_is_not_asked_about_a_change_they_may_not_make(team):
    asked = []
    client = FakeClient(routed(
        "service", "request_chequebook", {"account_id": "ACC2001", "leaves": 25}
    ))
    r = assistant(team, client, confirm=lambda t: asked.append(t) or True).ask("chequebook")
    assert asked == []
    assert specialist_tool_result(r)["content"].startswith("Not permitted")
