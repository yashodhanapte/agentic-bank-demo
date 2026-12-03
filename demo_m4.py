"""Milestone 4 demo: a coordinator, three specialists, authorisation and confirmation.

    python demo_m4.py --list                              no API key needed
    python demo_m4.py "your question"                     one question, signed in as CUST001
    python demo_m4.py --chat                              a conversation (type 'quit' to leave)
    python demo_m4.py --as CUST002 "your question"        sign in as the other customer

CUST001 owns ACC1001 and ACC1002. CUST002 owns ACC2001. Try these:
    python demo_m4.py "What is the balance of my chequing account ACC1001?"
    python demo_m4.py "Show my November 2026 statement for ACC1001, and the balance of ACC1002"
    python demo_m4.py "Order a 50 leaf chequebook for ACC1001"        (you will be asked to confirm)
    python demo_m4.py --as CUST002 "What is the balance of ACC1001?"   (not permitted)
    python demo_m4.py --as CUST002 "Order a chequebook for ACC1001"    (not permitted, no prompt)
    python demo_m4.py "Transfer 500 dollars from ACC1001 to ACC2001"   (no such feature)

The sign-in is mocked. Confirmation prompts come from THIS program, not from a model: no
model can answer them for you. All data is fake.
"""

import argparse
import sys

from dotenv import load_dotenv

from bank_agents.auth import POLICIES, mock_login
from bank_agents.coordinator import BankAssistant
from bank_agents.errors import AgentError, ModelCallError
from bank_agents.logging_setup import configure_logging
from bank_agents.specialists import SPECIALISTS, SpecialistTeam

load_dotenv()
configure_logging()


def confirm_in_terminal(text: str) -> bool:
    print(f"\n  >>> CONFIRM: {text}")
    try:
        return input("  >>> Go ahead? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:  # no keyboard attached: treat as "no"
        return False


def show_overview() -> None:
    print("\nSigned-in customers (mocked sign-in):")
    for customer in ("CUST001", "CUST002"):
        s = mock_login(customer)
        print(f"  {customer}: accounts {', '.join(sorted(s.account_ids))}")

    print("\nCoordinator tools (each one runs a whole specialist):")
    for name, spec in SPECIALISTS.items():
        print(f"  ask_{name}_agent: {spec.description}")

    print("\nAuthorisation rules, checked in code before any tool runs:")
    for tool, p in POLICIES.items():
        needs = []
        if p.account_fields:
            needs.append("account must be the customer's own")
        if p.customer_fields:
            needs.append("must be the signed-in customer")
        if p.confirm:
            needs.append("customer must confirm")
        print(f"  {tool}: {'; '.join(needs)}")
    print("  any other tool: refused (fail closed)")


def run(customer: str, questions) -> None:
    try:
        session = mock_login(customer, confirm=confirm_in_terminal)
    except ValueError:
        sys.exit(f"Unknown customer '{customer}'. Use CUST001 or CUST002.")

    with SpecialistTeam() as team:
        assistant = BankAssistant(team, session)
        history = None
        for question in questions():
            try:
                reply = assistant.ask(question, history=history)
            except ModelCallError as e:
                sys.exit(
                    f"The model call failed ({e}). Check that ANTHROPIC_API_KEY is set in "
                    ".env and that your Console account has credits."
                )
            except AgentError as e:
                sys.exit(f"The assistant stopped before finishing: {type(e).__name__}: {e}")
            history = reply.coordinator.messages
            print(f"\n{reply.answer}")
            print(
                f"\n[run {reply.run_id}: coordinator {reply.coordinator.steps} steps, "
                f"specialists {reply.specialists_used}, tokens {reply.input_tokens} in / "
                f"{reply.output_tokens} out]\n"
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
        if line.lower() in ("quit", "exit", ""):
            return
        yield line


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--chat", action="store_true")
    parser.add_argument("--as", dest="customer", default="CUST001")
    parser.add_argument("question", nargs="*")
    args = parser.parse_args()

    if args.list:
        show_overview()
    elif args.chat:
        run(args.customer, chat_questions)
    elif args.question:
        run(args.customer, one_question(" ".join(args.question)))
    else:
        print(__doc__)
