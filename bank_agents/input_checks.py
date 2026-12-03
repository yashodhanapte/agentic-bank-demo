"""Boundary checks on the customer's message (Milestone 5). They run BEFORE any model call.

Rejecting bad input here costs nothing, while a model call costs money and gives bad input a
chance to do something. Rules:
  * must be text, and not empty after trimming
  * not longer than the limit (long input is a cost and an injection risk)
  * no control characters (such as NUL), which have no place in a chat message
  * invisible formatting characters (zero-width and text-direction marks) are removed,
    because they can hide instructions from a person reading the log

This does NOT try to detect "prompt injection" in the text with keyword lists: attackers
rephrase, and a list gives false confidence. The real defences are in code and sit elsewhere:
authorisation (auth.py), confirmation of changes, tool-input validation (tools.py) and
least-privilege tools.
"""

import unicodedata

from .errors import InputRejected


def check_user_message(text, max_chars: int) -> str:
    """Return the cleaned message, or raise InputRejected with a fixed, safe sentence."""
    if not isinstance(text, str):
        raise InputRejected("the message must be text")

    kept = []
    for char in text:
        category = unicodedata.category(char)
        if category == "Cc" and char not in "\n\r\t":
            raise InputRejected("the message contains unsupported characters")
        if category == "Cf":  # zero-width joiners, bidi marks and the like
            continue
        kept.append(char)
    cleaned = "".join(kept).strip()

    if not cleaned:
        raise InputRejected("the message is empty")
    if len(cleaned) > max_chars:
        raise InputRejected(f"the message is too long (the limit is {max_chars} characters)")
    return cleaned
