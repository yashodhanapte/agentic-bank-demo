"""Offline tests for the Agent. A scripted fake client stands in for the real API,
so these run in a second, cost nothing and need no API key."""

import logging
from dataclasses import replace

import pytest

from bank_agents.agent import Agent
from bank_agents.config import Settings
from bank_agents.pii import redact
from bank_agents.errors import (
    ResponseTruncated,
    StepLimitExceeded,
    TokenBudgetExceeded,
    ToolDenied,
)
from bank_agents.tools import Tool
from helpers import FakeClient, reply, text, tool_use

FAST = Settings(tool_retry_delay=0)


def echo_tool(func=None):
    return Tool(
        name="echo",
        description="Echo a lowercase word.",
        input_schema={
            "type": "object",
            "properties": {
                "word": {"type": "string", "pattern": "[a-z]+", "maxLength": 10}
            },
            "required": ["word"],
        },
        func=func or (lambda word: f"echo:{word}"),
    )


def make_agent(replies, settings=FAST, tool=None):
    client = FakeClient(replies)
    agent = Agent("test", "system prompt", [tool or echo_tool()], settings, client)
    return agent, client


def tool_result_of(result):
    """The tool_result the agent sent back (third message in the conversation)."""
    return result.messages[2]["content"][0]


# ---- tests ------------------------------------------------------------------
def test_answers_without_tools():
    agent, _ = make_agent([reply([text("hi")])])
    result = agent.run("hello")
    assert result.answer == "hi"
    assert result.tools_called == []
    assert result.steps == 1


def test_tool_call_then_answer():
    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"),
         reply([text("done")])]
    )
    result = agent.run("say abc")
    assert result.answer == "done"
    assert result.tools_called == ["echo"]
    assert result.steps == 2
    tr = tool_result_of(result)
    assert tr["tool_use_id"] == "t1"
    assert tr["content"] == "echo:abc"
    assert tr["is_error"] is False


def test_invalid_input_is_reported_and_tool_is_not_run():
    ran = []
    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="ABC123")], stop="tool_use"),
         reply([text("sorry")])],
        tool=echo_tool(func=lambda word: ran.append(word)),
    )
    result = agent.run("x")
    tr = tool_result_of(result)
    assert tr["is_error"] is True
    assert tr["content"].startswith("Invalid input")
    assert "ABC123" not in tr["content"]  # values never echoed back
    assert ran == []


@pytest.mark.parametrize(
    "bad_inputs",
    [{}, {"word": ""}, {"word": 123}, {"word": True}, {"word": "a" * 11},
     {"word": "abc", "extra": "x"}],
)
def test_validation_rejects_bad_inputs(bad_inputs):
    agent, _ = make_agent([reply([text("unused")])])
    from bank_agents.errors import ToolInputError

    with pytest.raises(ToolInputError):
        agent.tools["echo"].validate(bad_inputs)


def test_validation_trims_spaces():
    agent, _ = make_agent([reply([text("unused")])])
    assert agent.tools["echo"].validate({"word": "  abc  "}) == {"word": "abc"}


def test_unknown_tool_is_reported():
    agent, _ = make_agent(
        [reply([tool_use("t1", "nope", word="a")], stop="tool_use"),
         reply([text("ok")])]
    )
    tr = tool_result_of(agent.run("x"))
    assert tr["is_error"] is True
    assert tr["content"] == "Unknown tool."


def test_tool_crash_gives_the_model_a_generic_message():
    def boom(word):
        raise RuntimeError("secret path C:\\private\\keys")

    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"),
         reply([text("sorry")])],
        tool=echo_tool(func=boom),
    )
    tr = tool_result_of(agent.run("x"))
    assert tr["is_error"] is True
    assert "secret" not in tr["content"]


def test_flaky_tool_is_retried_until_it_works():
    attempts = []

    def flaky(word):
        attempts.append(1)
        if len(attempts) < 3:
            raise ConnectionError("blip")
        return "ok"

    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"),
         reply([text("fine")])],
        tool=echo_tool(func=flaky),
    )
    tr = tool_result_of(agent.run("x"))
    assert len(attempts) == 3
    assert tr["is_error"] is False
    assert tr["content"] == "ok"


def test_flaky_tool_gives_up_after_the_last_attempt():
    attempts = []

    def always_down(word):
        attempts.append(1)
        raise ConnectionError("down")

    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"),
         reply([text("sorry")])],
        tool=echo_tool(func=always_down),
    )
    tr = tool_result_of(agent.run("x"))
    assert len(attempts) == FAST.tool_attempts
    assert tr["is_error"] is True


def test_step_limit_raises():
    looping = [
        reply([tool_use(f"t{i}", "echo", word="a")], stop="tool_use")
        for i in range(10)
    ]
    agent, _ = make_agent(looping, settings=replace(FAST, max_steps=3))
    with pytest.raises(StepLimitExceeded):
        agent.run("x")


def test_token_budget_raises():
    looping = [
        reply([tool_use(f"t{i}", "echo", word="a")], stop="tool_use", tin=600)
        for i in range(10)
    ]
    agent, client = make_agent(looping, settings=replace(FAST, max_total_tokens=1000))
    with pytest.raises(TokenBudgetExceeded):
        agent.run("x")
    assert len(client.calls) == 2  # stopped as soon as the budget was crossed


def test_truncated_reply_raises():
    agent, _ = make_agent([reply([text("cut off mid-sen")], stop="max_tokens")])
    with pytest.raises(ResponseTruncated):
        agent.run("x")


def test_history_is_carried_into_the_next_run():
    agent, client = make_agent([reply([text("again")])])
    history = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "ok"},
    ]
    agent.run("second", history=history)
    sent = client.calls[0]["messages"]
    assert [m["content"] for m in sent[:2]] == ["first", "ok"]


# ---- Milestone 4: refusals and retries ---------------------------------------------
def test_a_denied_tool_gives_the_model_a_clear_refusal_and_is_not_retried():
    calls = []

    def refuse(word):
        calls.append(word)
        raise ToolDenied("that account is not available to this customer")

    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"), reply([text("no")])],
        tool=echo_tool(refuse),
    )
    result = agent.run("go")
    content = tool_result_of(result)
    assert content["is_error"] is True
    assert content["content"] == "Not permitted: that account is not available to this customer"
    assert calls == ["abc"]  # tried once, never repeated


def test_a_tool_marked_retry_false_runs_once_even_if_it_times_out():
    calls = []

    def flaky(word):
        calls.append(word)
        raise TimeoutError

    tool = echo_tool(flaky)
    tool = Tool(tool.name, tool.description, tool.input_schema, tool.func, retry=False)
    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"), reply([text("sorry")])],
        tool=tool,
    )
    result = agent.run("go")
    assert len(calls) == 1
    assert tool_result_of(result)["is_error"] is True


def test_a_normal_tool_is_still_retried_on_timeout():
    calls = []

    def flaky(word):
        calls.append(word)
        raise TimeoutError

    agent, _ = make_agent(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"), reply([text("sorry")])],
        tool=echo_tool(flaky),
    )
    agent.run("go")
    assert len(calls) == FAST.tool_attempts


# ---- Milestone 5: redaction and result limits --------------------------------------
def test_the_users_message_is_redacted_before_the_model_sees_it():
    client = FakeClient([reply([text("ok")])])
    agent = Agent("test", "x", [echo_tool()], FAST, client, redactor=redact)
    agent.run("my card is 4111 1111 1111 1111")
    sent = client.calls[0]["messages"][0]["content"]
    assert sent == "my card is [CARD]"


def test_tool_results_are_redacted_before_the_model_sees_them():
    client = FakeClient(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"), reply([text("ok")])]
    )
    tool = echo_tool(lambda word: "contact jo@example.com")
    agent = Agent("test", "x", [tool], FAST, client, redactor=redact)
    result = agent.run("go")
    assert tool_result_of(result)["content"] == "contact [EMAIL]"


def test_redaction_is_logged_as_kinds_and_counts_never_values(caplog):
    client = FakeClient([reply([text("ok")])])
    agent = Agent("test", "x", [echo_tool()], FAST, client, redactor=redact)
    with caplog.at_level(logging.INFO, logger="bank_agents.agent"):
        agent.run("jo@example.com and 4111 1111 1111 1111")
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "redacted CARD=1,EMAIL=1" in logged
    assert "example.com" not in logged and "4111" not in logged


def test_without_a_redactor_text_passes_unchanged():
    client = FakeClient([reply([text("ok")])])
    Agent("test", "x", [echo_tool()], FAST, client).run("jo@example.com")
    assert client.calls[0]["messages"][0]["content"] == "jo@example.com"


def test_an_oversized_tool_result_is_cut_and_the_cut_is_logged(caplog):
    client = FakeClient(
        [reply([tool_use("t1", "echo", word="abc")], stop="tool_use"), reply([text("ok")])]
    )
    tool = echo_tool(lambda word: "x" * 500)
    agent = Agent("test", "x", [tool], replace(FAST, max_tool_result_chars=100), client)
    with caplog.at_level(logging.WARNING, logger="bank_agents.agent"):
        result = agent.run("go")
    content = tool_result_of(result)["content"]
    assert content == "x" * 100 + " [truncated]"
    assert any("result truncated (500 chars)" in r.getMessage() for r in caplog.records)
