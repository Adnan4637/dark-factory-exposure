"""Spec section 12: retries.

Requirement groups:
  R12.key     Idempotency-Key required on the seven POST endpoints, 1 to 200 characters
  R12.replay  same key and same body: the first response again, nothing done twice
  R12.reuse   same key, different body or path: 409 idempotency_key_reuse
  R12.scope   keys belong to the caller, not to its token
  R12.order   a repeat is recognised before stale_time; a first refusal is replayed
"""
from __future__ import annotations

import pytest

from api import error, new_key, ok


def same(first, again):
    assert (again.status_code, again.json()) == (first.status_code, first.json()), (
        first.text, again.text)


# --- the key header -------------------------------------------------------------------------

def writes(f):
    """A valid first request for each of the seven POST endpoints (callable with a key)."""
    f.libz(("1.0.0",))
    ok(f.advisory("A0", ranges=[{"introduced": None, "fixed": None}]), 201)
    return {
        "release": lambda key: f.release("libz", "2.0.0", 0, key=key),
        "advisory": lambda key: f.advisory("A1", key=key),
        "exploited": lambda key: f.exploit("A0", 0, key=key),
        "scan": lambda key: f.scan("d1", 0, {"libz": "1.0.0"}, key=key),
        "change": lambda key: f.change("d1", 0, criticality=2, key=key),
        "token": lambda key: f.token("new-token-1", 0, role="feed", key=key),
        "plan": lambda key: f.plan(0, 1, key=key),
    }


KINDS = ["release", "advisory", "exploited", "scan", "change", "token", "plan"]


@pytest.mark.parametrize("kind", KINDS)
def test_missing_or_invalid_key_is_422_and_changes_nothing(fleet, kind):
    call = writes(fleet)[kind]
    for key in (None, "", "k" * 201, "k" * 500):
        error(call(key), 422, "validation_failed")
    assert fleet.summary()["day"] == 0
    # the request was not done: with a good key it still works the first time
    assert call(new_key()).status_code in (200, 201)


@pytest.mark.parametrize("kind", KINDS)
def test_keys_of_1_and_200_characters_are_accepted(fleet, kind):
    call = writes(fleet)[kind]
    assert call("k" * 200).status_code in (200, 201)


def test_one_character_key(fleet):
    ok(fleet.release("libz", "1.0.0", 0, key="x"), 201)


@pytest.mark.parametrize("path", ["/summary", "/exposures", "/deployments/d1"])
def test_gets_need_no_key(fleet, path):
    ok(fleet.get(fleet.ops, path), 200)


# --- replays --------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_a_repeat_returns_the_first_response_again(fleet, kind):
    call = writes(fleet)[kind]
    key = new_key()
    first = call(key)
    assert first.status_code in (200, 201)
    for _ in range(3):
        same(first, call(key))


def test_a_repeated_release_makes_no_second_release(fleet):
    key = new_key()
    first = fleet.release("libz", "1.0.0", 0, key=key)
    same(first, fleet.release("libz", "1.0.0", 0, key=key))
    error(fleet.release("libz", "1.0.0", 0), 409, "already_released")


def test_a_repeated_advisory_is_not_already_exists(fleet):
    key = new_key()
    first = fleet.advisory("A1", key=key)
    again = fleet.advisory("A1", key=key)
    same(first, again)
    assert again.status_code == 201


def test_a_repeated_exploited_flag_is_not_already_exploited_and_keeps_its_day(fleet):
    ok(fleet.advisory("A1"), 201)
    key = new_key()
    first = ok(fleet.exploit("A1", 4, key=key), 200)
    again = fleet.exploit("A1", 4, key=key)
    same(first, again)
    assert fleet.advisory_record("A1")["exploited_day"] == 4


def test_a_repeated_plan_is_not_already_planned_and_makes_no_second_plan(fleet):
    fleet.exposed()
    key = new_key()
    first = ok(fleet.plan(0, 3, key=key), 201)
    same(first, fleet.plan(0, 3, key=key))
    error(fleet.plan(0, 3), 409, "already_planned")


def test_an_old_scan_repeated_does_not_overwrite_a_newer_one(fleet):
    fleet.libz()
    key = new_key()
    first = ok(fleet.scan("d1", 1, {"libz": "1.0.0"}, key=key), 200)
    ok(fleet.scan("d1", 2, {"libz": "1.1.0"}), 200)
    again = fleet.scan("d1", 1, {"libz": "1.0.0"}, key=key)
    same(first, again)                              # the first response, not a stale_time
    assert fleet.deployment("d1")["packages"] == [{"package": "libz", "version": "1.1.0"}]
    assert fleet.deployment("d1")["last_scan_day"] == 2


def test_an_old_change_repeated_does_not_overwrite_a_newer_one(fleet):
    key = new_key()
    first = ok(fleet.change("d1", 1, criticality=2, key=key), 200)
    ok(fleet.change("d1", 2, criticality=4), 200)
    same(first, fleet.change("d1", 1, criticality=2, key=key))
    assert fleet.deployment("d1")["criticality"] == 4


def test_a_repeated_token_request_does_not_rotate_again_or_say_token_taken(fleet):
    key = new_key()
    first = ok(fleet.token("tok-b", 0, team_id="t1", key=key), 200)
    same(first, fleet.token("tok-b", 0, team_id="t1", key=key))
    ok(fleet.get("tok-b", "/deployments/d1"), 200)
    ok(fleet.token("tok-c", 1, team_id="t1"), 200)
    same(first, fleet.token("tok-b", 0, team_id="t1", key=key))
    error(fleet.get("tok-b", "/deployments/d1"), 401, "unauthenticated")   # not re-activated
    ok(fleet.get("tok-c", "/deployments/d1"), 200)


def test_a_repeat_is_recognised_before_the_stale_check(fleet):
    key = new_key()
    first = ok(fleet.release("libz", "1.0.0", 3, key=key), 201)
    ok(fleet.release("libz", "1.0.1", 40), 201)
    again = fleet.release("libz", "1.0.0", 3, key=key)
    same(first, again)
    assert again.status_code == 201
    # a new request with a new key at day 3 is stale
    error(fleet.release("libz", "1.0.2", 3), 409, "stale_time")


def test_a_first_refusal_is_replayed_even_when_the_state_has_changed(fleet):
    fleet.libz(("1.0.0",))
    key = new_key()
    first = error(fleet.scan("d1", 0, {"libz": "1.0.0", "libq": "1.0.0"}, key=key), 409,
                  "unknown_release")
    ok(fleet.release("libq", "1.0.0", 0), 201)
    again = fleet.scan("d1", 0, {"libz": "1.0.0", "libq": "1.0.0"}, key=key)
    same(first, again)
    assert again.status_code == 409
    assert fleet.deployment("d1")["packages"] == []
    ok(fleet.scan("d1", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)       # a new key works


def test_a_first_stale_refusal_is_replayed(fleet):
    ok(fleet.release("libz", "1.0.0", 9), 201)
    key = new_key()
    first = error(fleet.release("libz", "1.0.1", 2, key=key), 409, "stale_time")
    same(first, fleet.release("libz", "1.0.1", 2, key=key))


def test_a_first_validation_refusal_is_replayed(fleet):
    key = new_key()
    first = error(fleet.release("libz", "bad", 0, key=key), 422, "validation_failed")
    same(first, fleet.release("libz", "bad", 0, key=key))


def test_a_first_409_already_released_is_replayed(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    key = new_key()
    first = error(fleet.release("libz", "1.0.0", 0, key=key), 409, "already_released")
    same(first, fleet.release("libz", "1.0.0", 0, key=key))


def test_replays_do_not_raise_the_highest_day(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 3, key=key), 201)
    ok(fleet.release("libz", "1.0.1", 5), 201)
    for _ in range(3):
        fleet.release("libz", "1.0.0", 3, key=key)
    assert fleet.summary()["day"] == 5


# --- reuse ----------------------------------------------------------------------------------

def test_same_key_different_body_is_409_key_reuse_and_changes_nothing(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    error(fleet.release("libz", "1.0.1", 0, key=key), 409, "idempotency_key_reuse")
    error(fleet.release("libz", "1.0.0", 1, key=key), 409, "idempotency_key_reuse")
    error(fleet.release("libq", "1.0.0", 0, key=key), 409, "idempotency_key_reuse")
    assert fleet.summary()["day"] == 0
    ok(fleet.release("libz", "1.0.1", 0), 201)                 # 1.0.1 was never made


def test_same_key_on_a_different_path_is_409_key_reuse(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    error(fleet.advisory("A1", key=key), 409, "idempotency_key_reuse")
    ok(fleet.advisory("A1"), 201)


def test_same_key_on_another_path_of_the_same_family_is_409(fleet):
    fleet.libz(("1.0.0",))
    key = new_key()
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}, key=key), 200)
    error(fleet.scan("d2", 0, {"libz": "1.0.0"}, key=key), 409, "idempotency_key_reuse")
    assert fleet.deployment("d2")["packages"] == []


def test_a_reused_key_after_a_refusal_is_still_reuse(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    key = new_key()
    error(fleet.release("libz", "1.0.0", 0, key=key), 409, "already_released")
    error(fleet.release("libz", "1.0.1", 0, key=key), 409, "idempotency_key_reuse")


def test_reuse_is_checked_before_stale_time(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 5, key=key), 201)
    ok(fleet.release("libz", "1.0.1", 9), 201)
    error(fleet.release("libz", "1.0.2", 6, key=key), 409, "idempotency_key_reuse")


def test_a_body_error_is_422_before_key_reuse(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    error(fleet.release("libz", "oops", 0, key=key), 422, "validation_failed")


# --- scope ----------------------------------------------------------------------------------

def test_keys_belong_to_the_caller(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    ok(fleet.plan(0, 1, key=key), 201)               # ops, same key string: independent
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}, key=key), 200)    # scanner too
    # and each still replays on its own
    assert fleet.release("libz", "1.0.0", 0, key=key).status_code == 201
    assert fleet.plan(0, 1, key=key).status_code == 201


def test_a_known_key_does_not_make_a_forbidden_call_allowed(fleet):
    key = new_key()
    ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    error(fleet.post(fleet.t1, "/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                     key=key), 403, "forbidden")


def test_a_caller_keeps_its_keys_when_it_gets_a_new_token(fleet):
    key = new_key()
    first = ok(fleet.release("libz", "1.0.0", 0, key=key), 201)
    ok(fleet.token("feed-2", 0, role="feed"), 200)
    error(fleet.api.post("/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                         token="feed-tok", key=key), 401, "unauthenticated")
    again = fleet.api.post("/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                           token="feed-2", key=key)
    same(first, again)
    error(fleet.api.post("/releases", {"package": "libz", "version": "9.0.0", "day": 0},
                         token="feed-2", key=key), 409, "idempotency_key_reuse")


def test_a_team_token_rotation_keeps_the_rotators_keys(fleet):
    """Ops' own keys survive ops asking for a team's token; a repeated rotation request keeps
    returning its first answer however often the team rotated since."""
    key = new_key()
    first = ok(fleet.token("t1-b", 0, team_id="t1", key=key), 200)
    ok(fleet.token("t1-c", 1, team_id="t1"), 200)
    ok(fleet.token("t1-d", 2, team_id="t1"), 200)
    same(first, fleet.token("t1-b", 0, team_id="t1", key=key))
    ok(fleet.get("t1-d", "/deployments/d1"), 200)
