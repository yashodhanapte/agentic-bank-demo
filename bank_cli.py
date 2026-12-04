"""The bank assistant, as a command-line chat. All data is fake.

    python bank_cli.py                       sign in as CUST001 and chat
    python bank_cli.py --as CUST002          sign in as the other customer
    python bank_cli.py --session work        resume a saved conversation (kept per customer)
    python bank_cli.py --debug               show log lines while you chat

Inside the chat:
    /trace     replay what happened inside your last request, as a timeline
    /clear     forget this conversation
    /help      this list
    /quit      leave

What it uses, in order, for every message: input checks, personal-data redaction, the saved
conversation, a coordinator that asks specialist agents, authorisation and confirmation in code,
and a trace id on every log line. See README.md for the architecture.
"""

import argparse
import logging
import sys

from dotenv import load_dotenv

from bank_agents.auth import mock_login
from bank_agents.config import Settings
from bank_agents.coordinator import BankAssistant
from bank_agents.errors import AgentError, InputRejected, ModelCallError
from bank_agents.logging_setup import configure_logging
from bank_agents.session_store import JsonFileSessionStore, SessionStoreError
from bank_agents.specialists import SpecialistTeam
from bank_agents.tracing import TraceCollector

HELP = "Commands: /trace (replay the last request), /clear (forget this chat), /help, /quit"


def confirm_in_terminal(text: str) -> bool:
    print(f"\n  >>> CONFIRM: {text}")
    try:
        return input("  >>> Go ahead? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--as", dest="customer", default="CUST001")
    parser.add_argument("--session", default="default")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--help", "-h", action="store_true")
    args = parser.parse_args()
    if args.help:
        print(__doc__)
        return 0

    load_dotenv()
    configure_logging(logging.INFO)
    if not args.debug:  # keep the chat clean; /trace still shows everything
        for handler in logging.getLogger().handlers:
            handler.setLevel(logging.ERROR)
    collector = TraceCollector().attach()

    try:
        session = mock_login(args.customer, confirm=confirm_in_terminal)
    except ValueError:
        print(f"Unknown customer '{args.customer}'. Use CUST001 or CUST002.")
        return 2

    settings = Settings()
    store = JsonFileSessionStore(".sessions", max_turns=settings.max_history_turns)
    try:
        resumed = len(store.load(args.customer, args.session)) // 2
    except SessionStoreError as e:
        print(f"Bad --session: {e}")
        return 2

    print(f"Signed in as {session.customer_id} (accounts: {', '.join(sorted(session.account_ids))}).")
    print(f"Session '{args.session}'" + (f": resuming {resumed} earlier turns." if resumed else ": new conversation."))
    print(HELP)

    last_trace = None
    with SpecialistTeam() as team:
        assistant = BankAssistant(team, session, store=store, session_id=args.session)
        while True:
            try:
                line = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if line == "/quit":
                return 0
            if line == "/help":
                print(HELP)
                continue
            if line == "/clear":
                store.clear(args.customer, args.session)
                print("Conversation cleared.")
                continue
            if line == "/trace":
                print(collector.timeline(last_trace) if last_trace else "No request yet.")
                continue
            try:
                reply = assistant.ask(line)
            except InputRejected as e:
                print(f"Not sent: {e}.")
                continue
            except ModelCallError as e:
                print(f"The model call failed ({e}). Check ANTHROPIC_API_KEY in .env and your credits.")
                continue
            except AgentError as e:
                print(f"I could not finish that request ({type(e).__name__}). Please try again.")
                continue
            last_trace = reply.trace_id
            print(f"\n{reply.answer}")
            removed = f"; removed from your message: {reply.redactions}" if reply.redactions else ""
            print(f"\n[trace {reply.trace_id}; {reply.input_tokens} tokens in, {reply.output_tokens} out{removed}]")


if __name__ == "__main__":
    sys.exit(main())
