"""Trace IDs (Milestone 6): one id follows one customer request across every agent."""

import logging

import pytest

from bank_agents import tracing
from bank_agents.auth import mock_login
from bank_agents.config import Settings
from bank_agents.coordinator import BankAssistant
from bank_agents.specialists import SpecialistTeam
from bank_agents.tracing import TraceCollector, current_trace_id, new_trace_id, trace_scope
from helpers import FakeClient, reply, text, tool_use


@pytest.fixture(scope="module")
def team():
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as t:
        yield t


@pytest.fixture
def collector():
    c = TraceCollector().attach()
    yield c
    c.detach()


def two_specialists():
    return [
        reply([tool_use("c1", "ask_accounts_agent", question="balance of ACC1001")], stop="tool_use"),
        reply([tool_use("s1", "get_balance", account_id="ACC1001")], stop="tool_use"),
        reply([text("accounts done")]),
        reply([tool_use("c2", "ask_transactions_agent", question="latest transactions on ACC1001")],
              stop="tool_use"),
        reply([tool_use("s2", "get_transactions", account_id="ACC1001")], stop="tool_use"),
        reply([text("transactions done")]),
        reply([text("Here is everything.")]),
    ]


def test_trace_ids_are_short_and_different():
    a, b = new_trace_id(), new_trace_id()
    assert a != b and len(a) == 8


def test_the_scope_sets_and_restores_the_current_trace():
    assert current_trace_id() == "-"
    with trace_scope("abc12345"):
        assert current_trace_id() == "abc12345"
        with trace_scope("inner000"):
            assert current_trace_id() == "inner000"
        assert current_trace_id() == "abc12345"
    assert current_trace_id() == "-"


def test_log_records_carry_the_trace_id(caplog):
    tracing.install()
    log = logging.getLogger("bank_agents.test")
    with caplog.at_level(logging.INFO, logger="bank_agents.test"):
        log.info("outside")
        with trace_scope("t1t1t1t1"):
            log.info("inside")
    traces = {r.getMessage(): r.trace for r in caplog.records}
    assert traces == {"outside": "-", "inside": "t1t1t1t1"}


def test_one_request_across_the_coordinator_and_two_specialists_has_one_trace(team, collector):
    a = BankAssistant(team, mock_login("CUST001"), client=FakeClient(two_specialists()))
    r = a.ask("balance and latest transactions for ACC1001")

    assert collector.trace_ids() == [r.trace_id]  # nothing was logged under any other trace
    runs = collector.runs(r.trace_id)
    assert set(runs.values()) == {"coordinator", "accounts-agent", "transactions-agent"}
    assert len(runs) == 3  # three separate runs, one trace
    assert r.coordinator.run_id == r.trace_id  # the coordinator's run id IS the trace id


def test_the_delegation_lines_link_each_specialist_run_to_the_trace(team, collector):
    a = BankAssistant(team, mock_login("CUST001"), client=FakeClient(two_specialists()))
    r = a.ask("go")
    lines = collector.lines(r.trace_id)
    for result in r.specialists:
        assert f"delegated to {result.agent} (run={result.run_id})" in lines


def test_two_requests_get_two_different_traces(team, collector):
    a = BankAssistant(team, mock_login("CUST001"), client=FakeClient([reply([text("a")]), reply([text("b")])]))
    first, second = a.ask("one"), a.ask("two")
    assert first.trace_id != second.trace_id
    assert set(collector.trace_ids()) == {first.trace_id, second.trace_id}


def test_confirmation_and_denial_lines_are_inside_the_trace(team, collector):
    replies = [
        reply([tool_use("c1", "ask_service_agent", question="order a chequebook for ACC1001")], stop="tool_use"),
        reply([tool_use("s1", "request_chequebook", account_id="ACC1001")], stop="tool_use"),
        reply([text("not ordered")]),
        reply([text("ok")]),
    ]
    a = BankAssistant(team, mock_login("CUST001", confirm=lambda t: False), client=FakeClient(replies))
    r = a.ask("order")
    lines = collector.lines(r.trace_id)
    assert any("confirmation declined" in line for line in lines)  # logged by auth.py
    assert any("denied: the customer did not confirm" in line for line in lines)


def test_a_caller_can_supply_the_trace_id(team, collector):
    a = BankAssistant(team, mock_login("CUST001"), client=FakeClient([reply([text("hi")])]))
    r = a.ask("hello", run_id="from-api")  # for example the id of an incoming web request
    assert r.trace_id == "from-api" and collector.trace_ids() == ["from-api"]


def test_the_timeline_is_readable_and_has_no_personal_data(team, collector):
    a = BankAssistant(team, mock_login("CUST001"), client=FakeClient([reply([text("hi")])]))
    r = a.ask("my card is 4111 1111 1111 1111")
    timeline = collector.timeline(r.trace_id)
    assert timeline.startswith(f"trace {r.trace_id}:")
    assert "redacted CARD=1" in timeline and "4111" not in timeline


def test_the_collector_keeps_only_the_most_recent_traces():
    c = TraceCollector(keep_traces=2)
    for name in ("a", "b", "c"):
        record = logging.LogRecord("bank_agents.x", logging.INFO, "f", 1, "msg " + name, None, None)
        record.trace = name
        c.emit(record)
    assert c.trace_ids() == ["b", "c"]


def test_an_unknown_trace_says_so():
    assert "no lines recorded" in TraceCollector().timeline("nope")
