"""Milestone 5 demo: input checks, personal-data redaction and a remembered conversation.

    python demo_m5.py --list                          no API key needed
    python demo_m5.py --redact "text with a card 4111 1111 1111 1111"   no API key needed
    python demo_m5.py "your question"                 one question (remembered under --session)
    python demo_m5.py --chat                          a conversation (type 'quit' to leave)
    python demo_m5.py --chat --session mychat         resume the same conversation later
    python demo_m5.py --as CUST002 "your question"    sign in as the other customer

Try these:
    python demo_m5.py --redact "Email jo@example.com, SIN 046 454 286, call 416-555-0100"
    python demo_m5.py "My card 4111 1111 1111 1111 was declined. What is the balance of ACC1001?"
    python demo_m5.py --chat --session demo        then ask "and ACC1002?" after quitting and resuming

Conversations are saved under .sessions/ (git-ignored), already redacted. All data is fake.
"""

import argparse
import sys

from dotenv import load_dotenv

from bank_agents.auth import mock_login
from bank_agents.config import Settings
from bank_agents.coordinator import BankAssistant
from bank_agents.errors import AgentError, InputRejected, ModelCallError
from bank_agents.logging_setup import configure_logging
from bank_agents.pii import redact
from bank_agents.session_store import JsonFileSessionStore, SessionStoreError
from bank_agents.specialists import SpecialistTeam

load_dotenv()
configure_logging()


def confirm_in_terminal(text: str) -> bool:
    print(f"\n  >>> CONFIRM: {text}")
    try:
        return input("  >>> Go ahead? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def show_overview() -> None:
    s = Settings()
    print("\nWhat happens to every customer message, in this order:")
    print(f"  1. boundary checks: text, not empty, at most {s.max_user_message_chars} characters,")
    print("     no control characters, invisible formatting characters removed")
    print("  2. redaction: emails, card numbers, SINs and phone numbers become [EMAIL] etc.")
    print("  3. history loaded from the session store (this customer's own sessions only)")
    print("  4. coordinator and specialists run; tool results are redacted and capped at")
    print(f"     {s.max_tool_result_chars} characters before the model sees them")
    print(f"  5. the redacted turn is saved (the last {s.max_history_turns} turns are kept)")


def show_redaction(text: str) -> None:
    clean, counts = redact(text)
    print(f"\nbefore: {text}\nafter:  {clean}\nfound:  {counts or 'nothing'}")


def run(customer: str, session_name: str, questions) -> None:
    try:
        session = mock_login(customer, confirm=confirm_in_terminal)
    except ValueError:
        sys.exit(f"Unknown customer '{customer}'. Use CUST001 or CUST002.")

    settings = Settings()
    store = JsonFileSessionStore(".sessions", max_turns=settings.max_history_turns)
    try:
        store.load(customer, session_name)  # fail early on a bad session name
    except SessionStoreError as e:
        sys.exit(f"Bad --session: {e}")

    with SpecialistTeam() as team:
        assistant = BankAssistant(team, session, store=store, session_id=session_name)
        for question in questions():
            try:
                reply = assistant.ask(question)
            except InputRejected as e:
                print(f"\nNot sent: {e}.\n")  # no model call was made
                continue
            except ModelCallError as e:
                sys.exit(
                    f"The model call failed ({e}). Check that ANTHROPIC_API_KEY is set in "
                    ".env and that your Console account has credits."
                )
            except AgentError as e:
                sys.exit(f"The assistant stopped before finishing: {type(e).__name__}: {e}")
            print(f"\n{reply.answer}")
            removed = f", removed from your message: {reply.redactions}" if reply.redactions else ""
            print(
                f"\n[run {reply.run_id}: specialists {reply.specialists_used}, tokens "
                f"{reply.input_tokens} in / {reply.output_tokens} out{removed}]\n"
            )


def one_question(text):
    return lambda: iter([text])


def chat_questions():
    print("Chat with the bank assistant. Type 'quit' to leave.")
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
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--redact", metavar="TEXT")
    parser.add_argument("--as", dest="customer", default="CUST001")
    parser.add_argument("--session", default="default")
    parser.add_argument("question", nargs="*")
    args = parser.parse_args()

    if args.list:
        show_overview()
    elif args.redact is not None:
        show_redaction(args.redact)
    elif args.chat:
        run(args.customer, args.session, chat_questions)
    elif args.question:
        run(args.customer, args.session, one_question(" ".join(args.question)))
    else:
        print(__doc__)
