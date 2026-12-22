"""Stage 2, "Yanked releases" and "Freezes": the two new POST endpoints.

Requirement groups:
  S2.yank.contract    POST /yanks: feed only, the 200 body, unknown_release, already_yanked
  S2.yank.validation  body checks as for a release; the version in the ecosystem's grammar
  S2.freeze.contract  POST /freezes: ops and a team's own deployments, the 201 body, 404
  S2.freeze.validation  from and until, extra and missing fields
  S2.retry            Idempotency-Key as in stage 1 section 12, for both endpoints
  S2.order            the order of checks of stage 1 section 4, for both endpoints
  S2.time             day, stale_time and the highest accepted day
  S2.durable          yanks and freezes survive a kill
"""
from __future__ import annotations

import pytest

from api import error, new_key, ok
from versions2 import ECOSYSTEMS, INVALID, of_length

NON_PLAIN = ("wren", "heron", "crane")
FIRST = {"plain": "1.0.0", "wren": "1.0.0", "heron": "1.0", "crane": "1.0-1"}


def same(first, again):
    assert (again.status_code, again.json()) == (first.status_code, first.json())


# --- yanks ----------------------------------------------------------------------------------

def test_a_yank_names_the_release_and_the_day(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    got = ok(fleet.yank("libz", "1.0.0", 4), 200).json()
    assert got == {"yank": {"ecosystem": "plain", "package": "libz", "version": "1.0.0", "day": 4}}


@pytest.mark.parametrize("eco", NON_PLAIN)
def test_a_yank_in_each_ecosystem(fleet, eco):
    ok(fleet.release("libz", FIRST[eco], 0, eco), 201)
    got = ok(fleet.yank("libz", FIRST[eco], 2, eco), 200).json()
    assert got == {"yank": {"ecosystem": eco, "package": "libz", "version": FIRST[eco],
                            "day": 2}}


def test_the_answer_names_the_release_as_it_was_released(fleet):
    ok(fleet.release("libz", "2.0", 0, "heron"), 201)
    got = ok(fleet.yank("libz", "0!2.0.0.0", 0, "heron"), 200).json()
    assert got["yank"]["version"] == "2.0"
    ok(fleet.release("libz", "1.0-1", 0, "crane"), 201)
    got = ok(fleet.yank("libz", "0:1.00-01", 0, "crane"), 200).json()
    assert got["yank"]["version"] == "1.0-1"
    ok(fleet.release("libz", "1.0.0+build.5", 0, "wren"), 201)
    got = ok(fleet.yank("libz", "1.0.0+other", 0, "wren"), 200).json()
    assert got["yank"]["version"] == "1.0.0+build.5"


def test_an_unreleased_version_is_409_unknown_release(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    error(fleet.yank("libz", "1.0.1", 0), 409, "unknown_release")
    error(fleet.yank("libq", "1.0.0", 0), 409, "unknown_release")
    error(fleet.yank("libz", "1.0.0", 0, "wren"), 409, "unknown_release")   # another package
    ok(fleet.yank("libz", "1.0.0", 0), 200)                  # the refusals changed nothing


def test_a_release_can_be_yanked_once_in_any_spelling(fleet):
    ok(fleet.release("libz", "2.0", 0, "heron"), 201)
    ok(fleet.yank("libz", "2", 0, "heron"), 200)
    error(fleet.yank("libz", "2", 0, "heron"), 409, "already_yanked")
    error(fleet.yank("libz", "2.0", 0, "heron"), 409, "already_yanked")
    error(fleet.yank("libz", "2.0.0.0.0", 3, "heron"), 409, "already_yanked")


def test_the_same_name_in_another_ecosystem_is_not_yanked(fleet):
    for eco in ("plain", "wren", "crane"):
        ok(fleet.release("libz", FIRST[eco] if eco != "crane" else "1.0", 0, eco), 201)
    ok(fleet.yank("libz", "1.0.0", 0, "wren"), 200)
    ok(fleet.yank("libz", "1.0.0", 0), 200)                  # plain: its own release
    ok(fleet.yank("libz", "1.0", 0, "crane"), 200)


def test_yanking_one_release_leaves_the_others(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.yank("libz", "1.1.0", 0), 200)
    ok(fleet.yank("libz", "1.0.0", 0), 200)
    ok(fleet.yank("libz", "1.2.0", 1), 200)
    error(fleet.release("libz", "1.1.0", 1), 409, "already_released")   # still released


def test_a_yanked_release_stays_released(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.yank("libz", "1.0.0", 1), 200)
    error(fleet.release("libz", "1.0.0", 2), 409, "already_released")
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": None}], day=2), 201)
    ok(fleet.scan("d1", 2, {"libz": "1.0.0"}), 200)          # a scan may report it
    assert [r["deployment_id"] for r in fleet.all_exposures()] == ["d1"]


@pytest.mark.parametrize("role", ["scanner", "ops", "t1"])
def test_only_the_feed_may_yank(fleet, role):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    token = {"scanner": fleet.scanner, "ops": fleet.ops, "t1": fleet.t1}[role]
    error(fleet.post(token, "/yanks", {"package": "libz", "version": "1.0.0", "day": 0}),
          403, "forbidden")
    ok(fleet.yank("libz", "1.0.0", 0), 200)                  # nothing was yanked by the refusals


def test_a_yank_needs_a_known_token(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    for token in (None, "nope"):
        error(fleet.post(token, "/yanks", {"package": "libz", "version": "1.0.0", "day": 0}),
              401, "unauthenticated")


@pytest.mark.parametrize("name,body", [
    ("no package", {"version": "1.0.0", "day": 0}),
    ("no version", {"package": "libz", "day": 0}),
    ("no day", {"package": "libz", "version": "1.0.0"}),
    ("empty body", {}),
    ("extra field", {"package": "libz", "version": "1.0.0", "day": 0, "force": True}),
    ("package number", {"package": 5, "version": "1.0.0", "day": 0}),
    ("empty package", {"package": "", "version": "1.0.0", "day": 0}),
    ("version number", {"package": "libz", "version": 1, "day": 0}),
    ("version null", {"package": "libz", "version": None, "day": 0}),
    ("day string", {"package": "libz", "version": "1.0.0", "day": "0"}),
    ("day float", {"package": "libz", "version": "1.0.0", "day": 1.5}),
    ("day negative", {"package": "libz", "version": "1.0.0", "day": -1}),
    ("day true", {"package": "libz", "version": "1.0.0", "day": True}),
    ("ecosystem other", {"package": "libz", "version": "1.0.0", "day": 0, "ecosystem": "npm"}),
    ("ecosystem empty", {"package": "libz", "version": "1.0.0", "day": 0, "ecosystem": ""}),
    ("ecosystem number", {"package": "libz", "version": "1.0.0", "day": 0, "ecosystem": 1}),
    ("not an object", [1, 2]),
])
def test_a_bad_yank_body_is_422(fleet, name, body):  # noqa: ARG001
    ok(fleet.release("libz", "1.0.0", 0), 201)
    error(fleet.post(fleet.feed, "/yanks", body), 422, "validation_failed")
    ok(fleet.yank("libz", "1.0.0", 0), 200)                  # still releasable and yankable once


@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_a_version_that_is_not_one_of_the_ecosystem_is_422(fleet, eco):
    ok(fleet.release("libz", FIRST[eco], 0, None if eco == "plain" else eco), 201)
    too_long = [] if eco == "plain" else [of_length(eco, 65)]
    for text in INVALID[eco][:8] + too_long + ["x" * 65]:
        error(fleet.yank("libz", text, 0, None if eco == "plain" else eco), 422,
              "validation_failed")


def test_a_malformed_json_body_is_422(fleet):
    for raw in (b"", b"{", b"null", b"[]", b'"x"'):
        resp = fleet.api.call("POST", "/yanks", raw=raw, token=fleet.feed)
        error(resp, 422, "validation_failed")


# --- freezes --------------------------------------------------------------------------------

def test_a_freeze_answers_201_with_the_freeze(fleet):
    got = ok(fleet.freeze("d1", 12, 15, 10), 201).json()
    assert got == {"freeze": {"deployment_id": "d1", "from": 12, "until": 15, "day": 10}}


def test_from_may_equal_day_and_until_may_equal_from(fleet):
    got = ok(fleet.freeze("d1", 7, 7, 7), 201).json()
    assert got == {"freeze": {"deployment_id": "d1", "from": 7, "until": 7, "day": 7}}
    ok(fleet.freeze("d3", 7, 400, 7), 201)


def test_a_team_freezes_its_own_deployments_only(fleet):
    ok(fleet.freeze("d1", 1, 2, 0, token=fleet.t1), 201)
    ok(fleet.freeze("d3", 1, 2, 0, token=fleet.t1), 201)
    error(fleet.freeze("d2", 1, 2, 0, token=fleet.t1), 404, "not_found")      # t2's
    ok(fleet.freeze("d2", 1, 2, 0, token=fleet.t2), 201)
    error(fleet.freeze("d1", 1, 2, 0, token=fleet.t2), 404, "not_found")
    ok(fleet.freeze("d1", 1, 2, 0), 201)                                      # ops: any


def test_an_unknown_deployment_is_404_for_ops_and_for_a_team(fleet):
    error(fleet.freeze("nope", 1, 2, 0), 404, "not_found")
    error(fleet.freeze("nope", 1, 2, 0, token=fleet.t1), 404, "not_found")
    error(fleet.freeze("D1", 1, 2, 0), 404, "not_found")                      # ids are exact


@pytest.mark.parametrize("role", ["feed", "scanner"])
def test_a_feed_or_scanner_may_not_freeze(fleet, role):
    token = fleet.feed if role == "feed" else fleet.scanner
    error(fleet.freeze("d1", 1, 2, 0, token=token), 403, "forbidden")


def test_a_freeze_needs_a_known_token(fleet):
    for token in (None, "nope"):
        error(fleet.api.post("/freezes", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0},
                             token=token, key=new_key()), 401, "unauthenticated")


@pytest.mark.parametrize("name,body", [
    ("no deployment", {"from": 1, "until": 2, "day": 0}),
    ("no from", {"deployment_id": "d1", "until": 2, "day": 0}),
    ("no until", {"deployment_id": "d1", "from": 1, "day": 0}),
    ("no day", {"deployment_id": "d1", "from": 1, "until": 2}),
    ("empty", {}),
    ("extra", {"deployment_id": "d1", "from": 1, "until": 2, "day": 0, "reason": "x"}),
    ("from before day", {"deployment_id": "d1", "from": 3, "until": 5, "day": 4}),
    ("until before from", {"deployment_id": "d1", "from": 5, "until": 4, "day": 0}),
    ("from negative", {"deployment_id": "d1", "from": -1, "until": 4, "day": 0}),
    ("day negative", {"deployment_id": "d1", "from": 1, "until": 4, "day": -1}),
    ("from string", {"deployment_id": "d1", "from": "1", "until": 4, "day": 0}),
    ("until float", {"deployment_id": "d1", "from": 1, "until": 4.0, "day": 0}),
    ("until null", {"deployment_id": "d1", "from": 1, "until": None, "day": 0}),
    ("from bool", {"deployment_id": "d1", "from": True, "until": 4, "day": 0}),
    ("deployment number", {"deployment_id": 1, "from": 1, "until": 4, "day": 0}),
    ("deployment null", {"deployment_id": None, "from": 1, "until": 4, "day": 0}),
    ("deployment empty", {"deployment_id": "", "from": 1, "until": 4, "day": 0}),
    ("not an object", [1]),
])
def test_a_bad_freeze_body_is_422(fleet, name, body):  # noqa: ARG001
    error(fleet.post(fleet.ops, "/freezes", body), 422, "validation_failed")
    error(fleet.post(fleet.t1, "/freezes", body), 422, "validation_failed")
    assert fleet.summary()["day"] == 0


def test_a_malformed_json_body_for_a_freeze_is_422(fleet):
    for raw in (b"", b"{", b"null", b"[]", b'"x"'):
        resp = fleet.api.call("POST", "/freezes", raw=raw, token=fleet.ops)
        error(resp, 422, "validation_failed")


def test_a_422_comes_before_the_404_of_a_freeze(fleet):
    error(fleet.freeze("nope", 3, 2, 0), 422, "validation_failed")
    error(fleet.post(fleet.t1, "/freezes", {"deployment_id": "d2", "from": 0, "until": 1,
                                            "day": 0, "extra": 1}), 422, "validation_failed")


def test_403_and_401_come_before_everything_for_a_freeze(fleet):
    error(fleet.api.post("/freezes", {"junk": 1}, token="bad", key=new_key()), 401,
          "unauthenticated")
    error(fleet.post(fleet.feed, "/freezes", {"junk": 1}), 403, "forbidden")


# --- retries --------------------------------------------------------------------------------

def writes(f):
    ok(f.release("libz", "1.0.0", 0), 201)
    ok(f.release("libz", "1.1.0", 0), 201)
    return {"yank": lambda key: f.yank("libz", "1.0.0", 0, key=key),
            "freeze": lambda key: f.freeze("d1", 1, 2, 0, key=key)}


@pytest.mark.parametrize("kind", ["yank", "freeze"])
def test_a_missing_or_invalid_key_is_422_and_nothing_is_done(fleet, kind):
    call = writes(fleet)[kind]
    for key in (None, "", "k" * 201):
        error(call(key), 422, "validation_failed")
    assert call(new_key()).status_code in (200, 201)         # the first time still works


@pytest.mark.parametrize("kind", ["yank", "freeze"])
def test_keys_of_1_and_200_characters_work(fleet, kind):
    call = writes(fleet)[kind]
    assert call("k" * 200).status_code in (200, 201)
    other = {"yank": lambda key: fleet.yank("libz", "1.1.0", 0, key=key),
             "freeze": lambda key: fleet.freeze("d3", 1, 2, 0, key=key)}[kind]
    assert other("k").status_code in (200, 201)


@pytest.mark.parametrize("kind", ["yank", "freeze"])
def test_a_repeat_returns_the_first_response_again(fleet, kind):
    call = writes(fleet)[kind]
    key = new_key()
    first = call(key)
    assert first.status_code in (200, 201)
    for _ in range(3):
        same(first, call(key))


def test_a_repeated_yank_is_not_already_yanked(fleet):
    call = writes(fleet)["yank"]
    key = new_key()
    first = ok(call(key), 200)
    same(first, call(key))
    error(fleet.yank("libz", "1.0.0", 0), 409, "already_yanked")      # a new key: really yanked


def test_a_first_refusal_of_a_yank_or_a_freeze_is_replayed(fleet):
    key = new_key()
    first = error(fleet.yank("libz", "9.9.9", 0, key=key), 409, "unknown_release")
    ok(fleet.release("libz", "9.9.9", 0), 201)
    same(first, fleet.yank("libz", "9.9.9", 0, key=key))
    ok(fleet.yank("libz", "9.9.9", 0), 200)
    key = new_key()
    first = error(fleet.freeze("zzz", 1, 2, 0, key=key), 404, "not_found")
    same(first, fleet.freeze("zzz", 1, 2, 0, key=key))
    key = new_key()
    first = error(fleet.freeze("d1", 5, 4, 0, key=key), 422, "validation_failed")
    same(first, fleet.freeze("d1", 5, 4, 0, key=key))


def test_the_same_key_with_another_body_or_path_is_409_reuse(fleet):
    writes(fleet)
    key = new_key()
    ok(fleet.yank("libz", "1.0.0", 0, key=key), 200)
    error(fleet.yank("libz", "1.1.0", 0, key=key), 409, "idempotency_key_reuse")
    error(fleet.yank("libz", "1.0.0", 1, key=key), 409, "idempotency_key_reuse")
    error(fleet.release("libz", "1.2.0", 0, key=key), 409, "idempotency_key_reuse")
    key = new_key()
    ok(fleet.freeze("d1", 1, 2, 0, key=key), 201)
    error(fleet.freeze("d1", 1, 3, 0, key=key), 409, "idempotency_key_reuse")
    error(fleet.freeze("d3", 1, 2, 0, key=key), 409, "idempotency_key_reuse")
    error(fleet.freeze("d1", 1, 2, 1, key=key), 409, "idempotency_key_reuse")
    error(fleet.plan(0, 1, key=key), 409, "idempotency_key_reuse")     # another path, same caller
    # and the book is clean: the 1.1.0 release can still be yanked, once
    ok(fleet.yank("libz", "1.1.0", 0), 200)


def test_keys_belong_to_the_caller(fleet):
    """A team and ops are two callers: the same key on the same path is not a replay."""
    key = new_key()
    first = ok(fleet.freeze("d1", 1, 2, 0, token=fleet.t1, key=key), 201)
    other = ok(fleet.freeze("d1", 4, 5, 0, token=fleet.ops, key=key), 201)
    assert other.json()["freeze"]["from"] == 4 and first.json()["freeze"]["from"] == 1
    same(first, fleet.freeze("d1", 1, 2, 0, token=fleet.t1, key=key))


def test_a_repeat_is_recognised_before_stale_time_and_after_a_kill(fleet, restart):
    writes(fleet)
    key_y, key_f = new_key(), new_key()
    first_y = ok(fleet.yank("libz", "1.0.0", 3, key=key_y), 200)
    first_f = ok(fleet.freeze("d1", 4, 6, 3, key=key_f), 201)
    ok(fleet.release("libz", "1.2.0", 40), 201)
    same(first_y, fleet.yank("libz", "1.0.0", 3, key=key_y))
    same(first_f, fleet.freeze("d1", 4, 6, 3, key=key_f))
    restart()
    same(first_y, fleet.yank("libz", "1.0.0", 3, key=key_y))
    same(first_f, fleet.freeze("d1", 4, 6, 3, key=key_f))
    error(fleet.yank("libz", "1.0.0", 40), 409, "already_yanked")


# --- time -----------------------------------------------------------------------------------

def test_a_yank_and_a_freeze_raise_the_highest_day(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.yank("libz", "1.0.0", 5), 200)
    assert fleet.summary()["day"] == 5
    ok(fleet.freeze("d1", 9, 12, 8), 201)
    assert fleet.summary()["day"] == 8


def test_an_earlier_day_than_the_highest_is_stale_time(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.release("libz", "1.1.0", 0), 201)
    ok(fleet.release("libz", "1.2.0", 20), 201)
    error(fleet.yank("libz", "1.0.0", 19), 409, "stale_time")
    error(fleet.freeze("d1", 25, 26, 19), 409, "stale_time")
    ok(fleet.yank("libz", "1.0.0", 20), 200)                 # the refusal did not yank it
    ok(fleet.freeze("d1", 25, 26, 20), 201)
    assert fleet.summary()["day"] == 20


def test_a_422_comes_before_stale_time_for_a_yank_and_a_freeze(fleet):
    ok(fleet.release("libz", "1.0.0", 20), 201)
    error(fleet.yank("libz", "bad", 5), 422, "validation_failed")
    error(fleet.post(fleet.feed, "/yanks", {"package": "libz", "version": "1.0.0", "day": 5,
                                            "extra": 1}), 422, "validation_failed")
    error(fleet.freeze("d1", 3, 9, 5), 422, "validation_failed")       # from is below day
    error(fleet.freeze("d1", 9, 8, 5), 422, "validation_failed")       # until is below from


def test_stale_time_comes_before_state_errors_for_a_yank(fleet):
    ok(fleet.release("libz", "1.0.0", 20), 201)
    ok(fleet.yank("libz", "1.0.0", 20), 200)
    error(fleet.yank("libz", "1.0.0", 5), 409, "stale_time")           # not already_yanked
    error(fleet.yank("libz", "9.9.9", 5), 409, "stale_time")           # not unknown_release


def test_a_state_error_does_not_raise_the_highest_day(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    error(fleet.yank("libz", "9.9.9", 30), 409, "unknown_release")
    error(fleet.freeze("nope", 31, 32, 30), 404, "not_found")
    assert fleet.summary()["day"] == 0
    ok(fleet.yank("libz", "1.0.0", 1), 200)


# --- durability -----------------------------------------------------------------------------

@pytest.mark.restarts
def test_yanks_and_freezes_survive_a_kill(fleet, restart):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.release("libz", "1.1.0", 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    ok(fleet.yank("libz", "1.1.0", 0), 200)
    ok(fleet.freeze("d1", 2, 3, 0), 201)
    restart()
    error(fleet.yank("libz", "1.1.0", 0), 409, "already_yanked")
    plan = ok(fleet.plan(0, 3), 201).json()["plan"]["upgrades"]
    assert all(u["version"] != "1.1.0" for u in plan)
    plan = ok(fleet.plan(2, 3), 201).json()["plan"]["upgrades"]
    assert plan == [] or all(u["deployment_id"] != "d1" for u in plan)
    plan = ok(fleet.plan(4, 3), 201).json()["plan"]["upgrades"]
    assert all(u["version"] != "1.1.0" for u in plan)
