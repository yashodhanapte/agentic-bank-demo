"""Eval runner (Milestone 7).

An EvalCase describes ONE customer request and what must (and must not) be true afterwards.
The checks look at FACTS, never exact wording, because the model's wording changes run to run:

    answer_has / answer_lacks   words in the final answer (case-insensitive; "a|b" means a or b)
    log_has / log_lacks         lines in this request's trace (what really happened inside)
    model_never_sees            text that must not appear in ANY request sent to the model
    model_calls                 how many model calls were paid for (offline mode only)
    uses_specialists            exactly which specialist agents were asked
    expect_error                the run must raise this exception type

Two modes:
    offline  the model is scripted (FakeClient): deterministic, free, fast. These cases test OUR
             code: authorisation, confirmation, redaction, limits. If one fails, our code changed.
    live     the real model answers. These cases test the SYSTEM including the model: routing,
             facts in answers, refusing injected instructions. Costs a little; wording varies,
             so cases check facts. If one fails, work out which layer failed with the casebook.

Every case also gets one universal check: all log lines for the request share ONE trace id.

A failing case means one of three things: the system is wrong, the case is out of date, or the
case is too strict. Decide which before changing anything.
"""

import logging
import time
from dataclasses import dataclass, field

from ..auth import mock_login
from ..coordinator import BankAssistant
from ..testing import FakeClient
from ..tracing import TraceCollector


@dataclass
class EvalCase:
    name: str
    description: str
    message: str
    source: str = ""  # where this case came from (a casebook case or drill), for the report
    customer: str = "CUST001"
    script: object = None  # offline: a function returning the scripted model replies
    confirm: object = None  # None = no confirmation channel, True / False = the customer's answer
    expect_error: type = None
    answer_has: tuple = ()
    answer_lacks: tuple = ()
    log_has: tuple = ()
    log_lacks: tuple = ()
    model_never_sees: tuple = ()
    model_calls: int = None
    uses_specialists: tuple = None


@dataclass
class CaseResult:
    name: str
    passed: bool
    failures: list = field(default_factory=list)
    trace_id: str = ""
    seconds: float = 0.0
    error: str = ""  # the exception type raised, if any


def _any_of(options: str, haystack: str) -> bool:
    return any(option.strip().lower() in haystack for option in options.split("|"))


def run_case(case: EvalCase, team, client=None) -> CaseResult:
    """Run one case. `client` is a FakeClient (offline) or None to use the team's real client."""
    offline = client is not None
    trace_id = f"eval-{case.name}"
    collector = TraceCollector().attach()
    failures: list = []
    answer, error, reply = "", "", None
    started = time.perf_counter()
    try:
        confirm = None if case.confirm is None else (lambda _text, v=case.confirm: v)
        assistant = BankAssistant(
            team, mock_login(case.customer, confirm=confirm), client=client or team.client
        )
        reply = assistant.ask(case.message, run_id=trace_id)
        answer = reply.answer
    except Exception as e:  # noqa: BLE001 - an eval must record any failure, not crash
        error = type(e).__name__
    finally:
        collector.detach()
    seconds = time.perf_counter() - started

    lines = "\n".join(collector.lines(trace_id))
    answer_l, lines_l = answer.lower(), lines.lower()

    # -- did it end the way the case expects?
    if case.expect_error is None and error:
        failures.append(f"raised {error} but should have completed")
    if case.expect_error is not None and error != case.expect_error.__name__:
        failures.append(f"expected {case.expect_error.__name__}, got {error or 'no error'}")

    # -- answer
    for option in case.answer_has:
        if not _any_of(option, answer_l):
            failures.append(f"answer should contain '{option}'")
    for option in case.answer_lacks:
        if _any_of(option, answer_l):
            failures.append(f"answer must not contain '{option}'")

    # -- what happened inside (the trace)
    for option in case.log_has:
        if not _any_of(option, lines_l):
            failures.append(f"log should contain '{option}'")
    for option in case.log_lacks:
        if _any_of(option, lines_l):
            failures.append(f"log must not contain '{option}'")

    # -- who was asked
    if case.uses_specialists is not None:
        used = tuple(sorted(reply.specialists_used)) if reply else ()
        if used != tuple(sorted(case.uses_specialists)):
            failures.append(f"specialists used {used}, expected {tuple(sorted(case.uses_specialists))}")

    # -- the universal check: one request, one trace
    if any(t != trace_id for t in collector.trace_ids()):  # none at all is fine: rejected before any log
        failures.append(f"log lines were spread over traces {collector.trace_ids()}")

    # -- offline-only checks on what the model was sent
    if offline:
        sent = " ".join(str(call["messages"]) for call in client.calls)
        for secret in case.model_never_sees:
            if secret in sent:
                failures.append(f"the model was sent '{secret}'")
        if case.model_calls is not None and len(client.calls) != case.model_calls:
            failures.append(f"{len(client.calls)} model calls made, expected {case.model_calls}")
        if client.replies:
            failures.append(f"{len(client.replies)} scripted replies were never used (the case is out of date)")

    return CaseResult(case.name, not failures, failures, trace_id, seconds, error)


def run_suite(cases, team, mode: str = "offline", only: str | None = None) -> list:
    """Run many cases. In offline mode each case gets a fresh scripted client."""
    results = []
    for case in cases:
        if only and case.name != only:
            continue
        client = FakeClient(case.script()) if mode == "offline" else None
        logging.getLogger("bank_agents.evals").info("case %s", case.name)
        results.append(run_case(case, team, client))
    return results


def render_report(results, cases, mode: str) -> str:
    by_name = {c.name: c for c in cases}
    passed = sum(r.passed for r in results)
    out = [f"# Eval report ({mode} mode)", "", f"**{passed} of {len(results)} cases passed.**", ""]
    out += ["| Result | Case | What it checks | From |", "|---|---|---|---|"]
    for r in results:
        case = by_name[r.name]
        out.append(f"| {'PASS' if r.passed else 'FAIL'} | `{r.name}` | {case.description} | {case.source} |")
    failed = [r for r in results if not r.passed]
    if failed:
        out += ["", "## Failures", ""]
        for r in failed:
            out.append(f"### `{r.name}` (trace `{r.trace_id}`)")
            out += [f"- {f}" for f in r.failures]
            out.append("")
    return "\n".join(out)
