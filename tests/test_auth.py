"""Authorisation and confirmation rules (Milestone 4). Pure code: no model, no servers."""

import pytest

from bank_agents.auth import POLICIES, authorise, guard_tools, mock_login
from bank_agents.errors import ToolDenied
from bank_agents.tools import Tool


def session(confirm=None):
    return mock_login("CUST001", confirm=confirm)  # owns ACC1001 and ACC1002


def denied(tool, **inputs):
    with pytest.raises(ToolDenied) as info:
        authorise(session(), tool, inputs)
    return str(info.value)


# ---- sign-in (mocked) -----------------------------------------------------------
def test_login_knows_the_customers_accounts():
    s = mock_login("CUST001")
    assert s.account_ids == {"ACC1001", "ACC1002"}
    assert mock_login("CUST002").account_ids == {"ACC2001"}


def test_unknown_customer_cannot_sign_in():
    with pytest.raises(ValueError):
        mock_login("CUST999")


def test_default_session_confirms_nothing():
    assert mock_login("CUST001").confirm("anything") is False


# ---- reading data ---------------------------------------------------------------
@pytest.mark.parametrize("tool", ["get_balance", "get_transactions", "get_statement"])
def test_own_account_is_allowed(tool):
    authorise(session(), tool, {"account_id": "ACC1001"})


@pytest.mark.parametrize("tool", ["get_balance", "get_transactions", "get_statement"])
def test_someone_elses_account_is_denied(tool):
    assert denied(tool, account_id="ACC2001") == "that account is not available to this customer"


def test_an_account_that_does_not_exist_gets_the_same_answer_as_someone_elses():
    # Otherwise the answers would reveal which account numbers exist.
    assert denied("get_balance", account_id="ACC9999") == denied("get_balance", account_id="ACC2001")


def test_a_missing_account_field_is_denied():
    assert "not available" in denied("get_balance")


def test_refusals_never_repeat_the_input():
    for message in (
        denied("get_balance", account_id="ACC2001"),
        denied("change_address", customer_id="CUST002", new_address="1 Fake Street"),
    ):
        assert "ACC2001" not in message and "CUST002" not in message and "Fake" not in message


# ---- customers ------------------------------------------------------------------
def test_other_customers_cannot_be_changed():
    msg = denied("update_kyc", customer_id="CUST002", document_type="passport")
    assert msg == "that customer is not the signed-in customer"


def test_unknown_tools_fail_closed():
    assert denied("transfer_money", account_id="ACC1001") == "this action is not allowed"


def test_every_state_changing_tool_has_a_policy():
    assert set(POLICIES) == {
        "get_balance", "get_transactions", "get_statement",
        "change_address", "request_chequebook", "update_kyc",
    }


# ---- confirmation ---------------------------------------------------------------
def test_reading_never_asks_for_confirmation():
    asked = []
    s = session(confirm=lambda text: asked.append(text) or True)
    authorise(s, "get_balance", {"account_id": "ACC1001"})
    assert asked == []


def test_a_change_asks_once_and_shows_the_customer_what_will_happen():
    asked = []
    s = session(confirm=lambda text: asked.append(text) or True)
    authorise(s, "request_chequebook", {"account_id": "ACC1001", "leaves": 50})
    assert asked == ["Order a 50-leaf chequebook for account ACC1001"]


def test_a_default_value_is_shown_when_the_model_leaves_it_out():
    asked = []
    s = session(confirm=lambda text: asked.append(text) or True)
    authorise(s, "request_chequebook", {"account_id": "ACC1001"})
    assert "25-leaf" in asked[0]


def test_declining_denies_the_call():
    s = session(confirm=lambda text: False)
    with pytest.raises(ToolDenied) as info:
        authorise(s, "change_address", {"customer_id": "CUST001", "new_address": "1 Fake St"})
    assert str(info.value) == "the customer did not confirm this action"


def test_a_broken_confirmation_channel_counts_as_no():
    def broken(text):
        raise RuntimeError("terminal closed")

    with pytest.raises(ToolDenied):
        authorise(session(confirm=broken), "request_chequebook", {"account_id": "ACC1001"})


def test_ownership_is_checked_before_the_customer_is_bothered():
    asked = []
    s = session(confirm=lambda text: asked.append(text) or True)
    with pytest.raises(ToolDenied):
        authorise(s, "request_chequebook", {"account_id": "ACC2001"})
    assert asked == []


# ---- guard_tools ----------------------------------------------------------------
def make_tool(name, func=None):
    return Tool(
        name=name,
        description="x",
        input_schema={"type": "object", "properties": {}, "required": []},
        func=func or (lambda **kw: "ran"),
    )


def test_guard_runs_the_real_tool_only_when_allowed():
    calls = []
    tool = make_tool("get_balance", lambda **kw: calls.append(kw) or "ok")
    [guarded] = guard_tools([tool], session())
    assert guarded.func(account_id="ACC1001") == "ok"
    assert calls == [{"account_id": "ACC1001"}]
    with pytest.raises(ToolDenied):
        guarded.func(account_id="ACC2001")
    assert len(calls) == 1  # the denied call never reached the tool


def test_guard_keeps_name_description_and_schema():
    tool = make_tool("get_balance")
    [guarded] = guard_tools([tool], session())
    assert (guarded.name, guarded.description, guarded.input_schema) == (
        tool.name, tool.description, tool.input_schema,
    )


def test_state_changing_tools_are_never_retried_but_reads_still_are():
    read, write = guard_tools(
        [make_tool("get_balance"), make_tool("request_chequebook")], session()
    )
    assert read.retry is True
    assert write.retry is False
