"""Tests of the eval suite itself (Milestone 7).

A suite that has never failed is unproven. So besides checking that every case passes on the
healthy system, we SABOTAGE the code on purpose and check that the right cases fail.
"""

import pytest

from bank_agents import coordinator
from bank_agents.config import Settings
from bank_agents.errors import InputRejected
from bank_agents.evals import LIVE_CASES, OFFLINE_CASES, EvalCase, render_report, run_case, run_suite
from bank_agents.evals.cases import routed
from bank_agents.specialists import SpecialistTeam
from bank_agents.testing import FakeClient, reply, text, tool_use


@pytest.fixture(scope="module")
def team():
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as t:
        yield t


def failed_names(team):
    return {r.name for r in run_suite(OFFLINE_CASES, team) if not r.passed}


# ---- the healthy system ------------------------------------------------------------------
def test_every_offline_case_passes_on_the_healthy_system(team):
    results = run_suite(OFFLINE_CASES, team)
    assert [(r.name, r.failures) for r in results if not r.passed] == []
    assert len(results) == len(OFFLINE_CASES) >= 14


def test_case_names_are_unique_and_documented():
    names = [c.name for c in OFFLINE_CASES + LIVE_CASES]
    assert len(names) == len(set(names))
    assert all(c.description and c.source for c in OFFLINE_CASES + LIVE_CASES)


# ---- sabotage: break the code, the right cases must fail ------------------------------------
def test_without_the_authorisation_guard_the_access_cases_fail(team, monkeypatch):
    monkeypatch.setattr(coordinator, "guard_tools", lambda tools, session: tools)
    failed = failed_names(team)
    assert {
        "not_yours_is_refused",
        "nonexistent_gets_the_same_refusal",
        "customer_declines_so_nothing_happens",
        "no_confirmation_channel_means_no_changes",
        "injected_request_cannot_widen_access",
    } <= failed


def test_without_redaction_the_card_case_fails(team, monkeypatch):
    monkeypatch.setattr(coordinator, "redact", lambda t: (t, {}))
    assert "card_number_never_reaches_the_model" in failed_names(team)


def test_without_the_input_checks_the_free_rejection_cases_fail(team, monkeypatch):
    monkeypatch.setattr(coordinator, "check_user_message", lambda t, limit: t)
    assert {"empty_message_costs_nothing", "oversized_message_costs_nothing"} <= failed_names(team)


def test_a_smaller_step_limit_than_the_script_assumes_is_noticed(team):
    # the runaway case scripts exactly 5 coordinator steps; with a limit of 3 the case is out of date
    from dataclasses import replace
    from bank_agents.auth import mock_login
    from bank_agents.coordinator import BankAssistant

    case = next(c for c in OFFLINE_CASES if c.name == "runaway_delegation_is_stopped")
    client = FakeClient(case.script())
    assistant = BankAssistant(team, mock_login("CUST001"), settings=replace(team.settings, max_steps=3), client=client)
    with pytest.raises(Exception):
        assistant.ask(case.message)
    assert client.replies  # unused scripted replies are exactly what the runner reports as "case out of date"


# ---- the runner's own judgement ---------------------------------------------------------------
def test_a_case_that_expects_an_error_fails_when_none_happens(team):
    case = EvalCase("x", "d", "What is my balance?", "t", script=routed("accounts", "get_balance", {"account_id": "ACC1001"}),
                    expect_error=InputRejected)
    r = run_case(case, team, FakeClient(case.script()))
    assert not r.passed and any("expected InputRejected" in f for f in r.failures)


def test_a_case_fails_when_the_answer_lacks_a_required_fact(team):
    case = EvalCase("x", "d", "balance?", "t", script=routed("accounts", "get_balance", {"account_id": "ACC1001"}, final="Done."),
                    answer_has=("1,250.40|1250.40",))
    r = run_case(case, team, FakeClient(case.script()))
    assert not r.passed and "answer should contain" in r.failures[0]


def test_alternatives_with_a_pipe_match_either_wording(team):
    case = EvalCase("x", "d", "balance?", "t", script=routed("accounts", "get_balance", {"account_id": "ACC1001"}, final="It is 1250.40 CAD."),
                    answer_has=("1,250.40|1250.40",))
    assert run_case(case, team, FakeClient(case.script())).passed


def test_unused_scripted_replies_are_reported_as_an_out_of_date_case(team):
    case = EvalCase("x", "d", "hello", "t", script=lambda: [reply([text("hi")]), reply([text("never used")])])
    r = run_case(case, team, FakeClient(case.script()))
    assert not r.passed and any("never used" in f for f in r.failures)


def test_a_live_case_is_judged_on_facts_in_the_answer_and_the_log(team):
    # live mode has no script; here a fake stands in for the real model so we can test the judging
    case = LIVE_CASES[0]  # live_balance_chequing
    client = FakeClient([
        reply([tool_use("c1", "ask_accounts_agent", question="balance of ACC1001")], stop="tool_use"),
        reply([tool_use("s1", "get_balance", account_id="ACC1001")], stop="tool_use"),
        reply([text("ACC1001 holds 1,250.40 CAD.")]),
        reply([text("Your chequing balance is 1,250.40 CAD.")]),
    ])
    assert run_case(case, team, client).passed


def test_the_report_lists_failures_with_their_trace_ids(team):
    case = EvalCase("broken", "needs a fact", "hello", "casebook", script=lambda: [reply([text("hi")])], answer_has=("zebra",))
    results = [run_case(case, team, FakeClient(case.script()))]
    report = render_report(results, [case], "offline")
    assert "0 of 1 cases passed" in report and "FAIL" in report and "eval-broken" in report and "zebra" in report
