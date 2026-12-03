"""Break-it drills (Milestone 5). Each drill breaks the system ON PURPOSE, with scripted model
replies, and prints the log lines it produced. No API key, no cost, runs in seconds.

    python drills.py --list          the drills
    python drills.py 3               run drill 3 and read its log
    python drills.py all             run them all

The point is practice: before you read the "diagnosis" line, look at the log and say out loud
(1) which layer failed, (2) what the cause is, (3) what test would catch it.
Every drill has a matching test written in Milestone 7 (eval cases).
"""

import io
import logging
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "tests"))

import anthropic  # noqa: E402
try:  # the SDK's HTTP library is named httpx2 in newer versions
    import httpx2 as httpx  # noqa: E402
except ImportError:
    import httpx  # noqa: E402
from helpers import FakeClient, reply, text, tool_use  # noqa: E402

from bank_agents.agent import Agent  # noqa: E402
from bank_agents.auth import mock_login  # noqa: E402
from bank_agents.config import Settings  # noqa: E402
from bank_agents.coordinator import BankAssistant  # noqa: E402
from bank_agents.errors import AgentError  # noqa: E402
from bank_agents.pii import redact  # noqa: E402
from bank_agents.specialists import SpecialistTeam  # noqa: E402
from bank_agents.tools import Tool  # noqa: E402

FAST = Settings(tool_retry_delay=0)


def lookup_tool(func=None):
    return Tool(
        name="lookup",
        description="Look up a lowercase word.",
        input_schema={
            "type": "object",
            "properties": {"word": {"type": "string", "pattern": "[a-z]+", "maxLength": 10}},
            "required": ["word"],
        },
        func=func or (lambda word: f"found:{word}"),
    )


def call(word="abc", n=1):
    return reply([tool_use(f"t{n}", "lookup", word=word)], stop="tool_use")


def bank_run(team, replies, customer="CUST001", confirm=None, message="go"):
    assistant = BankAssistant(team, mock_login(customer, confirm=confirm), client=FakeClient(replies))
    return assistant.ask(message)


def routed(specialist, tool_name, inputs, final="Done."):
    return [
        reply([tool_use("c1", f"ask_{specialist}_agent", question="the request")], stop="tool_use"),
        reply([tool_use("s1", tool_name, **inputs)], stop="tool_use"),
        reply([text("specialist answer")]),
        reply([text(final)]),
    ]


# ---- the drills: each returns (outcome_text) after breaking something -------------------
def d1_loop():
    agent = Agent("demo-agent", "x", [lookup_tool()], FAST, FakeClient([call(n=i) for i in range(9)]))
    try:
        agent.run("go")
    except AgentError as e:
        return f"raised {type(e).__name__}"


def d2_bad_tool_input():
    agent = Agent("demo-agent", "x", [lookup_tool()], FAST,
                  FakeClient([call("NOT-LOWERCASE-123"), reply([text("Sorry, that failed.")])]))
    return "answer: " + agent.run("go").answer


def d3_not_your_account(team):
    r = bank_run(team, routed("accounts", "get_balance", {"account_id": "ACC2001"}, "I cannot show that."))
    return "customer sees: " + r.answer


def d4_declined(team):
    r = bank_run(team, routed("service", "request_chequebook", {"account_id": "ACC1001"}, "Not ordered."),
                 confirm=lambda t: False)
    return "customer sees: " + r.answer


def d5_flaky(team=None):
    state = {"n": 0}

    def flaky(word):
        state["n"] += 1
        if state["n"] < 3:
            raise ConnectionError("backend hiccup")
        return "found:" + word

    agent = Agent("demo-agent", "x", [lookup_tool(flaky)], FAST,
                  FakeClient([call(), reply([text("Found it.")])]))
    return "answer: " + agent.run("go").answer


def d6_giant_result():
    agent = Agent("demo-agent", "x", [lookup_tool(lambda word: "row " * 3000)],
                  replace(FAST, max_tool_result_chars=200), FakeClient([call(), reply([text("ok")])]))
    return "answer: " + agent.run("go").answer


def d7_personal_data():
    agent = Agent("demo-agent", "x", [lookup_tool()], FAST, FakeClient([reply([text("ok")])]), redactor=redact)
    agent.run("card 4111 1111 1111 1111 and email jo@example.com")
    return "the model was sent: " + agent.client.calls[0]["messages"][0]["content"]


def d8_model_down():
    class Down:
        messages = None

        def __init__(self):
            self.messages = self

        def create(self, **kw):
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.invalid"))

    agent = Agent("demo-agent", "x", [lookup_tool()], FAST, Down())
    try:
        agent.run("go")
    except AgentError as e:
        return f"raised {type(e).__name__}"


def d9_cut_off():
    agent = Agent("demo-agent", "x", [lookup_tool()], FAST,
                  FakeClient([reply([text("Your balance is 1,2")], stop="max_tokens")]))
    try:
        agent.run("go")
    except AgentError as e:
        return f"raised {type(e).__name__}"


def d10_budget():
    agent = Agent("demo-agent", "x", [lookup_tool()], replace(FAST, max_total_tokens=1000),
                  FakeClient([reply([tool_use(f"t{i}", "lookup", word="a")], stop="tool_use", tin=600)
                              for i in range(5)]))
    try:
        agent.run("go")
    except AgentError as e:
        return f"raised {type(e).__name__}"


# (number, title, function, needs_team, symptom, diagnosis)
DRILLS = [
    (1, "The agent loops", d1_loop, False,
     "A run takes forever and costs money.",
     "Reasoning layer: five tool_use steps in a row and no end_turn, so the step limit stopped it. "
     "The signal is the ABSENCE of end_turn. Cause to investigate: tool output that does not help "
     "the model finish, or a vague prompt."),
    (2, "The model sends a bad tool input", d2_bad_tool_input, False,
     "The answer says something failed.",
     "Tool layer, caught at the boundary: ok=False with no 'failed:' line means the input was rejected "
     "by the schema check before the tool ran (a 'failed:' line would mean the tool itself broke). "
     "Cause: unclear tool description or schema. Fix the description, not the model."),
    (3, "Someone asks for an account that is not theirs", d3_not_your_account, True,
     "The customer is told the account is unavailable.",
     "Authorisation layer worked: 'denied' is logged with a fixed reason, the backend never ran. "
     "Nothing to fix. This is the log line you show an interviewer as proof of fail-closed."),
    (4, "The customer says no to a confirmation", d4_declined, True,
     "The chequebook is not ordered.",
     "Confirmation layer worked: declined is logged, the tool never ran. A no is final: no retry."),
    (5, "A backend that fails twice, then works", d5_flaky, False,
     "Nothing visible to the customer, except a slower answer.",
     "Tool layer: retries for transient errors. The 'attempt 1/3 failed' warnings are the only trace. "
     "If you see attempt 3/3 failed often, the backend is the problem, not the agent."),
    (6, "A tool returns far too much", d6_giant_result, False,
     "Costs creep up; answers get vaguer.",
     "Context layer: output was cut before the model saw it. A 'truncated' warning on a tool you did "
     "not expect means that tool needs paging or a narrower query."),
    (7, "A customer types a card number and email", d7_personal_data, False,
     "Nothing visible, which is the point.",
     "Privacy layer: placeholders replaced the values before the model. The log shows kinds and counts, "
     "never values. If a value ever appears in a log, redaction has a gap."),
    (8, "The model service is unreachable", d8_model_down, False,
     "The customer gets a clean error, not a crash.",
     "Model layer: the SDK's own retries were exhausted. Look at the error TYPE in the log. Check the "
     "API status page, your key and your credits before touching code."),
    (9, "The answer is cut off", d9_cut_off, False,
     "A half sentence about money, which is dangerous.",
     "Model layer: stop_reason was max_tokens. A half answer is never shown. Fix: raise max_tokens or "
     "ask for shorter answers. Never ship a truncated balance."),
    (10, "The run spends too many tokens", d10_budget, False,
     "Cost alert.",
     "Cost layer: the token budget stopped the run. Look at tokens_in growing per step: every step "
     "re-sends the whole history, so cost grows faster than steps."),
]


def run_drill(number, team):
    n, title, fn, needs_team, symptom, diagnosis = next(d for d in DRILLS if d[0] == number)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("  %(levelname)-7s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    outcome = fn(team) if needs_team else fn()
    print(f"\n=== Drill {n}: {title} ===")
    print(f"What the customer or operator notices: {symptom}")
    print("Outcome: " + str(outcome))
    print("What the log shows:")
    print(stream.getvalue().rstrip() or "  (nothing)")
    print(f"Diagnosis: {diagnosis}")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "--list"
    if arg == "--list":
        for n, title, *_ in DRILLS:
            print(f"  {n:>2}  {title}")
        print("\nRun one with:  python drills.py 3     (or: python drills.py all)")
    else:
        wanted = [d[0] for d in DRILLS] if arg == "all" else [int(arg)]
        with SpecialistTeam(settings=FAST) as team:
            for number in wanted:
                run_drill(number, team)
