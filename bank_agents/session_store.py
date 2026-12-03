"""Session store (Milestone 5): remembers the conversation between turns.

The model is stateless, so a conversation only exists if our code saves it and sends it back.
Design choices worth knowing:

  * We store the CONVERSATION, not the machinery: the customer's (redacted) message and the
    final answer of each turn. Tool calls and raw tool results are not stored. That keeps the
    store free of raw account data, keeps the history small (every stored token is paid for
    again on each later turn), and avoids storing the SDK's internal block objects. If the
    model needs data again, it calls the tool again.
  * Only the most recent turns are kept (`max_turns`), which bounds cost.
  * A session belongs to a CUSTOMER. The key is (customer_id, session_id), where customer_id
    comes from the signed-in session, so one customer can never load another's history by
    guessing a session id.
  * IDs are checked against a strict pattern before they touch a file path, so a session id
    like "../../secrets" cannot escape the storage folder.
  * Text must be redacted BEFORE it is saved (BankAssistant does this).
"""

import copy
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("bank_agents.session_store")

_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CUSTOMER_ID = re.compile(r"CUST[0-9]{3}")


class SessionStoreError(ValueError):
    """A bad customer or session id. Messages never repeat the id."""


def _check_ids(customer_id: str, session_id: str) -> None:
    if not isinstance(customer_id, str) or not _CUSTOMER_ID.fullmatch(customer_id):
        raise SessionStoreError("invalid customer id")
    if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id):
        raise SessionStoreError("invalid session id (letters, digits, - and _ only, 64 max)")


def _valid_messages(data) -> bool:
    return isinstance(data, list) and all(
        isinstance(m, dict)
        and m.get("role") in ("user", "assistant")
        and isinstance(m.get("content"), str)
        for m in data
    )


class SessionStore:
    """Shared logic. Subclasses decide where the messages live."""

    def __init__(self, max_turns: int = 10):
        self.max_turns = max_turns

    # -- subclasses implement these three --------------------------------------
    def _read(self, customer_id, session_id) -> list:
        raise NotImplementedError

    def _write(self, customer_id, session_id, messages) -> None:
        raise NotImplementedError

    def _delete(self, customer_id, session_id) -> None:
        raise NotImplementedError

    # -- the public interface ---------------------------------------------------
    def load(self, customer_id: str, session_id: str) -> list:
        """Messages in API format, oldest first. Empty if the session does not exist."""
        _check_ids(customer_id, session_id)
        return copy.deepcopy(self._read(customer_id, session_id))

    def save_turn(self, customer_id: str, session_id: str, user_text: str, answer_text: str):
        _check_ids(customer_id, session_id)
        messages = self._read(customer_id, session_id)
        messages += [
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": answer_text},
        ]
        messages = messages[-2 * self.max_turns :]  # whole turns only, so it starts with "user"
        self._write(customer_id, session_id, messages)

    def clear(self, customer_id: str, session_id: str) -> None:
        _check_ids(customer_id, session_id)
        self._delete(customer_id, session_id)


class InMemorySessionStore(SessionStore):
    """Lives and dies with the program. Good for tests and for a single process."""

    def __init__(self, max_turns: int = 10):
        super().__init__(max_turns)
        self._data: dict = {}

    def _read(self, customer_id, session_id):
        return copy.deepcopy(self._data.get((customer_id, session_id), []))

    def _write(self, customer_id, session_id, messages):
        self._data[(customer_id, session_id)] = list(messages)

    def _delete(self, customer_id, session_id):
        self._data.pop((customer_id, session_id), None)


class JsonFileSessionStore(SessionStore):
    """One JSON file per session: <folder>/<customer_id>/<session_id>.json (git-ignored).

    A stand-in for a real database or cache (Redis, for example) behind the same interface.
    """

    def __init__(self, folder="sessions", max_turns: int = 10):
        super().__init__(max_turns)
        self.folder = Path(folder)

    def _path(self, customer_id, session_id) -> Path:
        return self.folder / customer_id / f"{session_id}.json"

    def _read(self, customer_id, session_id):
        path = self._path(customer_id, session_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.warning("session file unreadable, starting empty")
            return []
        if not _valid_messages(data):
            log.warning("session file has an unexpected shape, starting empty")
            return []
        return data

    def _write(self, customer_id, session_id, messages):
        path = self._path(customer_id, session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(messages, indent=2), encoding="utf-8")
        os.replace(temporary, path)  # a crash mid-write never leaves half a file

    def _delete(self, customer_id, session_id):
        try:
            self._path(customer_id, session_id).unlink()
        except FileNotFoundError:
            pass
