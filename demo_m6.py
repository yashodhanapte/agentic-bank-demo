"""Milestone 6 demo: one trace id per customer request, and a timeline you can replay.

    python demo_m6.py --simulate            no API key needed: a scripted request that uses two specialists
    python demo_m6.py "your question"       a real request, then its timeline
    python demo_m6.py --chat                a conversation; each answer is followed by its trace id
                                            (type 'trace' to replay the last timeline, 'quit' to leave)
    python demo_m6.py --as CUST002 "..."    sign in as the other customer

Every log line now starts with trace=<id>. To investigate one customer complaint you filter the
logs by that one id instead of guessing which lines belong together:
    python demo_m6.py "..." 2>&1 | findstr abc12345        (PowerShell)
All data is fake.
"""

import argparse
import sys

from dotenv import load_dotenv

from bank_agents.auth import mock_login
from bank_agents.config import Settings
from bank_agents.coordinator import BankAssistant
from bank_agents.errors import AgentError, InputRejected, ModelCallError
from bank_agents.logging_setup import configure_logging
from bank_agents.specialists import SpecialistTeam
from bank_agents.testing import FakeClient, reply, text, tool_use
from bank_agents.tracing import TraceCollector

load_dotenv()
configure_logging()
collector = TraceCollector().attach()


def confirm_in_terminal(text_: str) -> bool:
    print(f"\n  >>> CONFIRM: {text_}")
    try:
        return input("  >>> Go ahead? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def simulate() -> None:
    script = [
        reply([tool_use("c1", "ask_accounts_agent", question="balance of ACC1001")], stop="tool_use"),
        reply([tool_use("s1", "get_balance", account_id="ACC1001")], stop="tool_use"),
        reply([text("ACC1001 balance is 1,250.40 CAD.")]),
        reply([tool_use("c2", "ask_transactions_agent", question="latest transactions on ACC1001")],
              stop="tool_use"),
        reply([tool_use("s2", "get_transactions", account_id="ACC1001")], stop="tool_use"),
        reply([text("Latest: Sample Grocery Mart, -84.30.")]),
        reply([text("Your balance is 1,250.40 CAD and your latest purchase was at Sample Grocery Mart.")]),
    ]
    print("Scripted model (no API call): one customer message that needs two specialists.\n")
    with SpecialistTeam(settings=Settings(tool_retry_delay=0)) as team:
        assistant = BankAssistant(team, mock_login("CUST001"), client=FakeClient(script))
        r = assistant.ask("What is my balance and what was my latest purchase on ACC1001?")
    print(f"\nanswer: {r.answer}\n")
    print(collector.timeline(r.trace_id))
    print("\nruns in this trace:", collector.runs(r.trace_id))
    print("three runs, one trace id: that is the whole point of Milestone 6.")


def run(customer: str, questions) -> None:
    try:
        session = mock_login(customer, confirm=confirm_in_terminal)
    except ValueError:
        sys.exit(f"Unknown customer '{customer}'. Use CUST001 or CUST002.")
    last = None
    with SpecialistTeam() as team:
        assistant = BankAssistant(team, session)
        history = None
        for question in questions():
            if question.lower() == "trace":
                print(collector.timeline(last) if last else "No request yet.")
                continue
            try:
                reply_ = assistant.ask(question, history=history)
            except InputRejected as e:
                print(f"\nNot sent: {e}.\n")
                continue
            except ModelCallError as e:
                sys.exit(f"The model call failed ({e}). Check ANTHROPIC_API_KEY in .env and your credits.")
            except AgentError as e:
                sys.exit(f"The assistant stopped before finishing: {type(e).__name__}: {e}")
            last = reply_.trace_id
            history = reply_.coordinator.messages
            print(f"\n{reply_.answer}\n\n[trace {reply_.trace_id}: specialists {reply_.specialists_used}, "
                  f"tokens {reply_.input_tokens} in / {reply_.output_tokens} out]\n")
        if last:
            print(collector.timeline(last))


def one_question(t):
    return lambda: iter([t])


def chat_questions():
    print("Chat with the bank assistant. 'trace' replays the last timeline, 'quit' leaves.")
    while True:
        try:
            line = input("\nyou> ").strip()
        except EOFError:
            return
        if line.lower() in ("quit", "exit"):
            return
        yield line


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--as", dest="customer", default="CUST001")
    parser.add_argument("question", nargs="*")
    args = parser.parse_args()
    if args.simulate:
        simulate()
    elif args.chat:
        run(args.customer, chat_questions)
    elif args.question:
        run(args.customer, one_question(" ".join(args.question)))
    else:
        print(__doc__)
