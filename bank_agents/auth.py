"""Authorisation and confirmation (Milestone 4). Enforced in CODE, never by the model.

Who is signed in comes from the session, which our code creates after (mocked) sign-in.
The model cannot change it. Every call to a tool passes through `authorise` first:

    1. Is there a rule for this tool?        No rule, no call (fail closed).
    2. Is the account one of the customer's? Otherwise: "not permitted".
    3. Is the customer the signed-in one?    Otherwise: "not permitted".
    4. Does it change something?             Then the CUSTOMER is asked to confirm, directly.

Refusals use fixed sentences. They never repeat the model's input and they treat "this
account does not exist" and "this account is someone else's" the same way, so an attacker
cannot use the answers to discover which account numbers exist.
"""

import logging
from dataclasses import dataclass, field, replace
from typing import Callable

from .backend.mock_bank import accounts_for_customer
from .errors import ToolDenied
from .tools import Tool

log = logging.getLogger("bank_agents.auth")


def _never_confirm(_text: str) -> bool:
    return False


@dataclass(frozen=True)
class Session:
    """Who is signed in, what they own, and how to ask them to confirm something."""

    customer_id: str
    account_ids: frozenset
    confirm: Callable[[str], bool] = _never_confirm  # safe default: nothing is confirmed


def mock_login(customer_id: str, confirm: Callable[[str], bool] | None = None) -> Session:
    """Mocked sign-in. A real system gets the identity from the bank's identity provider."""
    accounts = accounts_for_customer(customer_id)
    if not accounts:
        raise ValueError("unknown customer")
    return Session(customer_id, frozenset(accounts), confirm or _never_confirm)


@dataclass(frozen=True)
class ToolPolicy:
    account_fields: tuple = ()  # inputs that must be one of the customer's accounts
    customer_fields: tuple = ()  # inputs that must be the signed-in customer
    confirm: str | None = None  # text shown to the customer; None = no confirmation needed
    defaults: dict = field(default_factory=dict)  # values to show when the model omits them


POLICIES = {
    "get_balance": ToolPolicy(account_fields=("account_id",)),
    "get_transactions": ToolPolicy(account_fields=("account_id",)),
    "get_statement": ToolPolicy(account_fields=("account_id",)),
    "change_address": ToolPolicy(
        customer_fields=("customer_id",),
        confirm="Change the address on file to: {new_address}",
    ),
    "request_chequebook": ToolPolicy(
        account_fields=("account_id",),
        confirm="Order a {leaves}-leaf chequebook for account {account_id}",
        defaults={"leaves": 25},
    ),
    "update_kyc": ToolPolicy(
        customer_fields=("customer_id",),
        confirm="Start an identity document update using your {document_type}",
    ),
}


def authorise(session: Session, tool_name: str, inputs: dict) -> None:
    """Return normally if the call is allowed, otherwise raise ToolDenied."""
    policy = POLICIES.get(tool_name)
    if policy is None:
        raise ToolDenied("this action is not allowed")

    for name in policy.account_fields:
        if inputs.get(name) not in session.account_ids:  # a missing field is denied too
            raise ToolDenied("that account is not available to this customer")
    for name in policy.customer_fields:
        if inputs.get(name) != session.customer_id:
            raise ToolDenied("that customer is not the signed-in customer")

    if policy.confirm is not None:
        _ask_customer(session, tool_name, policy, inputs)


def _ask_customer(session: Session, tool_name: str, policy: ToolPolicy, inputs: dict) -> None:
    try:
        text = policy.confirm.format(**{**policy.defaults, **inputs})
    except (KeyError, IndexError):
        raise ToolDenied("this action cannot be confirmed") from None

    # The text (it contains the customer's own details) goes to the customer only, never to a log.
    log.info("tool=%s confirmation requested", tool_name)
    try:
        approved = bool(session.confirm(text))
    except Exception as e:  # a broken confirmation channel counts as "no"
        log.error("tool=%s confirmation failed: %s", tool_name, type(e).__name__)
        approved = False
    if not approved:
        log.info("tool=%s confirmation declined", tool_name)
        raise ToolDenied("the customer did not confirm this action")
    log.info("tool=%s confirmation granted", tool_name)


def guard_tools(tools: list, session: Session) -> list:
    """Wrap every tool so that `authorise` runs first, on the exact inputs that will be used.

    Tools that need confirmation are also switched to retry=False: after a timeout we cannot
    know whether the first attempt already went through, so repeating it could double-submit.
    """
    return [_guard(tool, session) for tool in tools]


def _guard(tool: Tool, session: Session) -> Tool:
    policy = POLICIES.get(tool.name)

    def guarded(**inputs):
        authorise(session, tool.name, inputs)
        return tool.func(**inputs)

    changes_state = policy is not None and policy.confirm is not None
    return replace(tool, func=guarded, retry=tool.retry and not changes_state)
