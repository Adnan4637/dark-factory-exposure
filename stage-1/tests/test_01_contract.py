"""Spec section 4 and 5: health, error envelope, tokens and roles, order of checks, reset.

Requirement groups:
  R4.health   GET /health is 200 once ready, no token
  R4.auth     401 for a missing/unknown token, 403 for a known token that may not make the call
  R4.order    token, role, path ids, body, repeated key, stale_time, state
  R4.reset    POST /_test/reset: 204, validation, atomic, state replaced
"""
from __future__ import annotations

import copy

import httpx
import pytest

from api import DEFAULT, error, ok
from conftest import std_reset

# --- health ---------------------------------------------------------------------------------


def test_health_is_200_without_a_token(anon):
    ok(anon.get("/health"), 200)


def test_unknown_path_ids_are_404_not_found_for_ops(fleet):
    error(fleet.get(fleet.ops, "/deployments/nope"), 404, "not_found")
    error(fleet.get(fleet.ops, "/advisories/nope"), 404, "not_found")


# --- authentication and roles ---------------------------------------------------------------

def endpoints(fleet):
    """(name, method, path, body, roles that may call it)."""
    return [
        ("release", "POST", "/releases", {"package": "libz", "version": "1.0.0", "day": 0},
         {"feed"}),
        ("advisory", "POST", "/advisories",
         {"advisory_id": "A9", "package": "libz",
          "ranges": [{"introduced": None, "fixed": None}],
          "severity": 1, "likelihood": 1, "day": 0}, {"feed"}),
        ("exploited", "POST", "/advisories/A1/exploited", {"day": 0}, {"feed"}),
        ("advisory read", "GET", "/advisories/A1", None, {"ops"}),
        ("scan", "POST", "/deployments/d1/scans", {"day": 0, "packages": []}, {"scanner"}),
        ("deployment read", "GET", "/deployments/d1", None, {"ops", "t1"}),
        ("change", "POST", "/deployments/d1/changes", {"day": 0, "criticality": 2}, {"ops"}),
        ("exposures", "GET", "/exposures", None, {"ops", "t1", "t2"}),
        ("plan", "POST", "/plans", {"day": 0, "slots": 1}, {"ops"}),
        ("token", "POST", "/tokens", {"role": "feed", "token": "x-new", "day": 0}, {"ops"}),
        ("summary", "GET", "/summary", None, {"ops"}),
    ]


CALLERS = ("feed", "scanner", "ops", "t1", "t2")


@pytest.mark.parametrize("index", range(11))
def test_missing_or_unknown_token_is_401(fleet, index):
    _, method, path, body, _ = endpoints(fleet)[index]
    for token in (None, "no-such-token", "ops-tok-", "OPS-TOK", "x" * 300):
        resp = fleet.api.call(method, path, DEFAULT if body is None else body, token=token)
        error(resp, 401, "unauthenticated")


@pytest.mark.parametrize("scheme", ["Basic ops-tok", "ops-tok", "Token ops-tok", "Bearer"])
def test_only_bearer_tokens_authenticate(fleet, scheme):
    resp = fleet.api.call("GET", "/summary", headers={"Authorization": scheme})
    error(resp, 401, "unauthenticated")


@pytest.mark.parametrize("index", range(11))
def test_role_matrix(fleet, index):
    """A known token that may not make the call is 403 forbidden; an allowed one is not
    refused for its role."""
    name, method, path, body, allowed = endpoints(fleet)[index]
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": None}]), 201)
    tokens = {"feed": fleet.feed, "scanner": fleet.scanner, "ops": fleet.ops,
              "t1": fleet.t1, "t2": fleet.t2}
    for who in CALLERS:
        if method == "POST":
            resp = fleet.post(tokens[who], path, body)
        else:
            resp = fleet.get(tokens[who], path)
        if name == "deployment read" and who == "t2":
            error(resp, 404, "not_found")          # another team's deployment is not found
        elif who in allowed:
            assert resp.status_code not in (401, 403), f"{name} as {who}: {resp.status_code}"
        else:
            error(resp, 403, "forbidden")


def test_team_reads_own_deployment_but_foreign_is_404_not_403(fleet):
    ok(fleet.get(fleet.t1, "/deployments/d1"), 200)
    ok(fleet.get(fleet.t1, "/deployments/d3"), 200)
    error(fleet.get(fleet.t1, "/deployments/d2"), 404, "not_found")
    error(fleet.get(fleet.t2, "/deployments/d1"), 404, "not_found")
    ok(fleet.get(fleet.t2, "/deployments/d2"), 200)
    ok(fleet.get(fleet.ops, "/deployments/d2"), 200)


def test_tokens_of_the_reset_are_independent_callers(fleet):
    """A team token is not an ops token and vice versa."""
    error(fleet.post(fleet.t1, "/plans", {"day": 0, "slots": 1}), 403, "forbidden")
    error(fleet.post(fleet.ops, "/releases", {"package": "libz", "version": "1.0.0", "day": 0}),
          403, "forbidden")


# --- order of checks ------------------------------------------------------------------------

def test_401_comes_before_404_and_422(fleet):
    resp = fleet.api.post("/deployments/nope/scans", {"junk": 1}, token="bad")
    error(resp, 401, "unauthenticated")


def test_403_comes_before_404_and_422(fleet):
    error(fleet.post(fleet.t1, "/deployments/nope/scans", {"junk": 1}), 403, "forbidden")
    error(fleet.post(fleet.feed, "/deployments/nope/changes", {"junk": 1}), 403, "forbidden")
    error(fleet.get(fleet.t1, "/advisories/nope"), 403, "forbidden")


def test_404_comes_before_422(fleet):
    error(fleet.post(fleet.scanner, "/deployments/nope/scans", {"junk": 1}), 404, "not_found")
    error(fleet.post(fleet.ops, "/deployments/nope/changes", {"junk": 1}), 404, "not_found")
    error(fleet.post(fleet.feed, "/advisories/nope/exploited", {"junk": 1}), 404, "not_found")


def test_404_comes_before_missing_idempotency_key(fleet):
    resp = fleet.post(fleet.scanner, "/deployments/nope/scans", {"day": 0, "packages": []},
                      key=None)
    error(resp, 404, "not_found")


def test_422_comes_before_stale_time(fleet):
    ok(fleet.release("libz", "1.0.0", 10), 201)
    error(fleet.release("libz", "bad", 5), 422, "validation_failed")
    error(fleet.post(fleet.feed, "/releases", {"package": "libz", "version": "1.0.1", "day": 5,
                                               "extra": 1}), 422, "validation_failed")
    error(fleet.post(fleet.ops, "/plans", {"day": 5, "slots": 5000}), 422, "validation_failed")


def test_stale_time_comes_before_state_errors(fleet):
    fleet.libz()
    ok(fleet.advisory("A1", day=10), 201)
    ok(fleet.exploit("A1", 10), 200)
    ok(fleet.plan(10, 1), 201)
    # day 5 is stale: that wins over already_released, unknown_release, already_exists,
    # already_exploited, already_planned and not_found of a token's team
    error(fleet.release("libz", "1.0.0", 5), 409, "stale_time")
    error(fleet.scan("d1", 5, {"libz": "9.9.9"}), 409, "stale_time")
    error(fleet.advisory("A1", day=5), 409, "stale_time")
    error(fleet.exploit("A1", 5), 409, "stale_time")
    error(fleet.plan(5, 1), 409, "stale_time")
    error(fleet.token("x-1", day=5, team_id="t1"), 409, "stale_time")
    error(fleet.change("d1", 5, criticality=2), 409, "stale_time")


def test_state_errors_after_stale_check(fleet):
    ok(fleet.release("libz", "1.0.0", 10), 201)
    error(fleet.release("libz", "1.0.0", 10), 409, "already_released")
    error(fleet.scan("d1", 10, {"libz": "9.9.9"}), 409, "unknown_release")
    ok(fleet.release("libz", "1.1.0", 10), 201)
    error(fleet.release("libz", "1.1.0", 11), 409, "already_released")


def test_missing_idempotency_key_is_422_after_valid_token_and_path(fleet):
    for path, body, token in (
            ("/releases", {"package": "libz", "version": "1.0.0", "day": 0}, fleet.feed),
            ("/plans", {"day": 0, "slots": 1}, fleet.ops),
            ("/deployments/d1/scans", {"day": 0, "packages": []}, fleet.scanner)):
        error(fleet.post(token, path, body, key=None), 422, "validation_failed")


# --- reset ----------------------------------------------------------------------------------

def test_reset_returns_204_and_replaces_all_state(fleet, base_url):
    fleet.exposed()
    ok(fleet.plan(9, 3), 201)
    assert fleet.summary()["day"] == 9
    other = std_reset()
    other["feed_token"], other["ops_token"], other["scanner_token"] = "f2", "o2", "s2"
    other["teams"] = [{"team_id": "tx", "token": "tx-tok"}]
    other["deployments"] = [{"deployment_id": "dx", "team_id": "tx", "criticality": 2,
                             "windows": [6]}]
    assert httpx.post(f"{base_url}/_test/reset", json=other, timeout=10).status_code == 204
    error(fleet.get(fleet.ops, "/summary"), 401, "unauthenticated")
    error(fleet.get("t1-tok", "/exposures"), 401, "unauthenticated")
    summary = ok(fleet.api.get("/summary", token="o2")).json()
    assert summary == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0,
                       "risk": 0}
    error(fleet.api.get("/deployments/d1", token="o2"), 404, "not_found")
    ok(fleet.api.get("/deployments/dx", token="o2"), 200)
    # no releases, advisories, scans or plans survive
    ok(fleet.api.post("/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                      token="f2"), 201)
    ok(fleet.api.post("/plans", {"day": 0, "slots": 1}, token="o2"), 201)
    error(fleet.api.get("/advisories/A1", token="o2"), 404, "not_found")
    dx = ok(fleet.api.get("/deployments/dx", token="o2")).json()["deployment"]
    assert dx["packages"] == [] and dx["last_scan_day"] is None


def test_reset_clears_the_highest_day_and_idempotency_keys(fleet, base_url):
    key = "same-key-after-reset"
    ok(fleet.release("libz", "1.0.0", 50, key=key), 201)
    assert fleet.summary()["day"] == 50
    assert httpx.post(f"{base_url}/_test/reset", json=std_reset(), timeout=10).status_code == 204
    assert fleet.summary()["day"] == 0
    # the same key with another body is not a reuse after a reset
    ok(fleet.post(fleet.feed, "/releases", {"package": "libx", "version": "2.0.0", "day": 1},
                  key=key), 201)


def test_reset_with_a_big_fleet(make_fleet):
    body = {"teams": [{"team_id": f"t{i}", "token": f"tok-t{i}"} for i in range(20)],
            "deployments": [{"deployment_id": f"d{i}", "team_id": f"t{i % 20}",
                             "criticality": 1 + i % 5, "windows": [i % 7]}
                            for i in range(300)],
            "feed_token": "f", "scanner_token": "s", "ops_token": "o"}
    f = make_fleet(body)
    ok(f.get("o", "/deployments/d299"), 200)
    ok(f.get("tok-t19", "/deployments/d299"), 200)
    error(f.get("tok-t0", "/deployments/d299"), 404, "not_found")


def mutations():
    def tweak(path, value):
        def run(body):
            node = body
            for step in path[:-1]:
                node = node[step]
            if value is _DELETE:
                del node[path[-1]]
            else:
                node[path[-1]] = value
            return body
        return run
    return [
        ("no teams key", tweak(["teams"], _DELETE)),
        ("no deployments key", tweak(["deployments"], _DELETE)),
        ("no feed_token", tweak(["feed_token"], _DELETE)),
        ("no scanner_token", tweak(["scanner_token"], _DELETE)),
        ("no ops_token", tweak(["ops_token"], _DELETE)),
        ("extra field", tweak(["extra"], 1)),
        ("empty feed token", tweak(["feed_token"], "")),
        ("token not a string", tweak(["ops_token"], 5)),
        ("team extra field", tweak(["teams", 0, "extra"], 1)),
        ("team no token", tweak(["teams", 0, "token"], _DELETE)),
        ("team empty id", tweak(["teams", 0, "team_id"], "")),
        ("team id not string", tweak(["teams", 0, "team_id"], 7)),
        ("deployment extra field", tweak(["deployments", 0, "extra"], 1)),
        ("deployment no windows", tweak(["deployments", 0, "windows"], _DELETE)),
        ("criticality 0", tweak(["deployments", 0, "criticality"], 0)),
        ("criticality 6", tweak(["deployments", 0, "criticality"], 6)),
        ("criticality string", tweak(["deployments", 0, "criticality"], "3")),
        ("criticality bool", tweak(["deployments", 0, "criticality"], True)),
        ("windows empty", tweak(["deployments", 0, "windows"], [])),
        ("windows duplicate", tweak(["deployments", 0, "windows"], [1, 1])),
        ("windows 7", tweak(["deployments", 0, "windows"], [7])),
        ("windows -1", tweak(["deployments", 0, "windows"], [-1])),
        ("windows not list", tweak(["deployments", 0, "windows"], 3)),
        ("windows string entry", tweak(["deployments", 0, "windows"], ["1"])),
        ("windows bool entry", tweak(["deployments", 0, "windows"], [True])),
        ("unknown team", tweak(["deployments", 0, "team_id"], "ghost")),
        ("duplicate team id", tweak(["teams", 1, "team_id"], "t1")),
        ("duplicate deployment id", tweak(["deployments", 1, "deployment_id"], "d1")),
        ("duplicate team token", tweak(["teams", 1, "token"], "t1-tok")),
        ("team token equals ops token", tweak(["teams", 1, "token"], "ops-tok")),
        ("feed token equals scanner token", tweak(["feed_token"], "scan-tok")),
        ("teams not a list", tweak(["teams"], {})),
    ]


_DELETE = object()


@pytest.mark.parametrize("name,mutate", mutations(), ids=[m[0] for m in mutations()])
def test_invalid_reset_is_422_and_changes_nothing(fleet, base_url, name, mutate):  # noqa: ARG001
    ok(fleet.release("libz", "1.0.0", 4), 201)
    body = mutate(copy.deepcopy(std_reset()))
    resp = httpx.post(f"{base_url}/_test/reset", json=body, timeout=10)
    error(resp, 422, "validation_failed")
    # the previous state is intact
    assert fleet.summary()["day"] == 4
    error(fleet.release("libz", "1.0.0", 4), 409, "already_released")


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b"null", b'"x"', b"12", b"\xff\xfe"])
def test_malformed_reset_bodies_are_422(fleet, base_url, raw):
    resp = httpx.post(f"{base_url}/_test/reset", content=raw,
                      headers={"Content-Type": "application/json"}, timeout=10)
    error(resp, 422, "validation_failed")
    assert fleet.summary()["day"] == 0


def test_punctuated_and_numeric_ids_are_accepted(make_fleet):
    body = {"teams": [{"team_id": "a.b:c_d-E", "token": "x"}],
            "deployments": [{"deployment_id": "9", "team_id": "a.b:c_d-E", "criticality": 1,
                             "windows": [6]}],
            "feed_token": "f", "scanner_token": "s", "ops_token": "o"}
    f = make_fleet(body)
    ok(f.get("x", "/deployments/9"), 200)
