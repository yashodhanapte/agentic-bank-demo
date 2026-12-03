"""Session store (Milestone 5). The same behaviour is checked on both implementations."""

import json

import pytest

from bank_agents.session_store import (
    InMemorySessionStore,
    JsonFileSessionStore,
    SessionStoreError,
)


@pytest.fixture(params=["memory", "file"])
def store(request, tmp_path):
    if request.param == "memory":
        return InMemorySessionStore(max_turns=3)
    return JsonFileSessionStore(tmp_path / "sessions", max_turns=3)


def test_an_unknown_session_is_empty(store):
    assert store.load("CUST001", "chat1") == []


def test_a_saved_turn_comes_back_in_api_format(store):
    store.save_turn("CUST001", "chat1", "hello", "hi there")
    assert store.load("CUST001", "chat1") == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ]


def test_turns_accumulate_in_order(store):
    store.save_turn("CUST001", "chat1", "q1", "a1")
    store.save_turn("CUST001", "chat1", "q2", "a2")
    assert [m["content"] for m in store.load("CUST001", "chat1")] == ["q1", "a1", "q2", "a2"]


def test_only_the_most_recent_whole_turns_are_kept(store):
    for n in range(1, 6):
        store.save_turn("CUST001", "chat1", f"q{n}", f"a{n}")
    kept = store.load("CUST001", "chat1")
    assert [m["content"] for m in kept] == ["q3", "a3", "q4", "a4", "q5", "a5"]
    assert kept[0]["role"] == "user"  # a conversation never starts with an assistant message


def test_one_customer_cannot_load_anothers_session_with_the_same_id(store):
    store.save_turn("CUST001", "chat1", "my private question", "my private answer")
    assert store.load("CUST002", "chat1") == []


def test_sessions_with_different_ids_are_separate(store):
    store.save_turn("CUST001", "a", "qa", "aa")
    store.save_turn("CUST001", "b", "qb", "ab")
    assert store.load("CUST001", "a")[0]["content"] == "qa"
    assert store.load("CUST001", "b")[0]["content"] == "qb"


def test_clear_removes_a_session_and_is_harmless_when_there_is_none(store):
    store.save_turn("CUST001", "chat1", "q", "a")
    store.clear("CUST001", "chat1")
    assert store.load("CUST001", "chat1") == []
    store.clear("CUST001", "chat1")


def test_changing_what_load_returned_does_not_change_the_store(store):
    store.save_turn("CUST001", "chat1", "q", "a")
    store.load("CUST001", "chat1")[0]["content"] = "tampered"
    assert store.load("CUST001", "chat1")[0]["content"] == "q"


@pytest.mark.parametrize(
    "customer, session",
    [
        ("CUST001", "../../secrets"),
        ("CUST001", "a/b"),
        ("CUST001", "a\\b"),
        ("CUST001", ""),
        ("CUST001", "x" * 65),
        ("CUST001", "has space"),
        ("CUST001", None),
        ("cust001", "chat1"),
        ("../CUST001", "chat1"),
        ("CUST1", "chat1"),
        (None, "chat1"),
    ],
)
def test_bad_ids_are_rejected_everywhere(store, customer, session):
    with pytest.raises(SessionStoreError):
        store.load(customer, session)
    with pytest.raises(SessionStoreError):
        store.save_turn(customer, session, "q", "a")
    with pytest.raises(SessionStoreError):
        store.clear(customer, session)


def test_the_error_never_repeats_the_bad_id(store):
    with pytest.raises(SessionStoreError) as info:
        store.load("CUST001", "../../etc/passwd")
    assert "passwd" not in str(info.value)


# ---- file store only -------------------------------------------------------------
def test_the_file_store_writes_inside_its_folder_only(tmp_path):
    folder = tmp_path / "sessions"
    JsonFileSessionStore(folder).save_turn("CUST001", "chat1", "q", "a")
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert written == [folder / "CUST001" / "chat1.json"]  # and no leftover .tmp file


def test_the_file_store_survives_a_restart(tmp_path):
    JsonFileSessionStore(tmp_path).save_turn("CUST001", "chat1", "q", "a")
    assert JsonFileSessionStore(tmp_path).load("CUST001", "chat1")[1]["content"] == "a"


@pytest.mark.parametrize("junk", ["not json at all", "{}", '[{"role": "system", "content": "x"}]', '[{"role": "user"}]'])
def test_a_damaged_session_file_means_an_empty_session_not_a_crash(tmp_path, junk):
    store = JsonFileSessionStore(tmp_path)
    store.save_turn("CUST001", "chat1", "q", "a")
    (tmp_path / "CUST001" / "chat1.json").write_text(junk, encoding="utf-8")
    assert store.load("CUST001", "chat1") == []
    store.save_turn("CUST001", "chat1", "q2", "a2")  # and it recovers
    assert json.loads((tmp_path / "CUST001" / "chat1.json").read_text())[0]["content"] == "q2"
