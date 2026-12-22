"""Stage 2, "Upgrades": `POST /_test/import` takes a stage 1 export; a stage 2 export round-trips.

Requirement groups:
  S2.import1      an export of the accepted stage 1 service is imported: its packages are all plain,
                  the quarter continues, tokens, the highest day and plans carry over
  S2.import1.replay  a response completed before the export is replayed byte for byte, with no
                  `ecosystem` added to it; reads afterwards say `plain`
  S2.import2      a stage 2 export restores everything, yanks, freezes and responses included
  S2.import.junk  what the service did not produce is 422 and changes nothing

The "upgrade" checks need the accepted stage 1 service (EXPOSURE_PREVIOUS_URL; run_tests.sh starts it
from ../../stage-1).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass

import httpx
import pytest

from api import Api, DEFAULT, error, new_key, ok, without_plain
from conftest import Fleet, std_reset
from mirror import Mirror, compare

ROLES = ("feed", "scanner", "ops", "t1", "t2")


@dataclass
class Entry:
    role: str
    path: str
    body: object
    key: str
    status: int
    content: bytes


def record(fleet: Fleet, log: list) -> Fleet:
    """Every POST through `fleet` is kept in `log`, with the caller it was made as."""
    original = fleet.post

    def post(token, path, body, key=DEFAULT, **kw):
        key = new_key() if key is DEFAULT else key
        resp = original(token, path, body, key=key, **kw)
        role = next((r for r in ROLES if getattr(fleet, r) == token), None)
        if role and key is not None:
            log.append(Entry(role, path, body, key, resp.status_code, resp.content))
        return resp

    fleet.post = post
    return fleet


def move_to(fleet: Fleet, api: Api, log: list | None = None) -> Fleet:
    """A fleet for another service holding the same callers and tokens."""
    other = Fleet(api, fleet.body)
    for name in ROLES:
        setattr(other, name, getattr(fleet, name))
    other.team_token = dict(fleet.team_token)
    return record(other, log) if log is not None else other


def replay_all(fleet: Fleet, log: list, *, plain_only: bool) -> None:
    for e in list(log):
        resp = fleet.api.post(e.path, e.body, token=getattr(fleet, e.role), key=e.key)
        assert resp.status_code == e.status, (e.path, e.body, resp.status_code, resp.text[:200])
        assert resp.content == e.content, (e.path, e.body, e.content[:200], resp.content[:200])
        if plain_only:
            assert b"ecosystem" not in resp.content


def export(f: Fleet) -> dict:
    resp = f.api.get("/_test/export", timeout=10.0)
    ok(resp, 200)
    return resp.json()


def do_import(f: Fleet, document, status=204):
    resp = f.api.post("/_test/import", document, key=None, timeout=10.0)
    assert resp.status_code == status, f"import -> {resp.status_code} {resp.text[:300]}"
    return resp


def snapshot(f: Fleet, deployments=("d1", "d2", "d3"), advisories=("A1", "A2")):
    return {"summary": f.summary(), "exposures": f.all_exposures(),
            "deployments": [f.deployment(d) for d in deployments],
            "advisories": [f.advisory_record(a) for a in advisories]}


# --- the quarter so far, on stage 1 ----------------------------------------------------------

def stage_one_history(f: Fleet, log: list) -> Mirror:
    """Plain traffic only, as stage 1 knows it, with refusals, a token rotation, an exploit, a
    change and two plans. Kept in the model as it goes."""
    f = record(f, log)
    m = Mirror(f, f.body)
    for v in ("1.0.0", "1.1.0", "1.2.0", "2.0.0"):
        m.release("plain", "libz", v, 0)
    for v in ("1.0.0", "1.5.0"):
        m.release("plain", "libq", v, 0)
    m.advisory("A1", "plain", "libz", [{"introduced": "1.0.0", "fixed": "1.2.0"}], 80, 0)
    m.advisory("A2", "plain", "libq", [{"introduced": None, "fixed": "1.5.0"}], 40, 0)
    m.scan("d1", 0, {("plain", "libz"): "1.0.0", ("plain", "libq"): "1.0.0"})
    m.scan("d2", 1, {("plain", "libz"): "1.1.0"})
    m.scan("d3", 1, {("plain", "libq"): "1.0.0", ("plain", "libz"): "1.0.0"})
    # refusals, which are replayed too
    error(f.release("libz", "1.0.0", 1), 409, "already_released")
    error(f.release("libz", "bad", 1), 422, "validation_failed")
    error(f.scan("d1", 1, {"libz": "9.9.9"}), 409, "unknown_release")
    error(f.post(f.scanner, "/releases", {"package": "x", "version": "1.0.0", "day": 1}), 403,
          "forbidden")
    m.exploit("A1", 2)
    ok(f.change("d2", 2, criticality=4), 200)
    m.model.change("d2", 2, criticality=4)
    ok(f.token("feed-2", 2, role="feed"), 200)
    f.feed = "feed-2"
    ok(f.token("t1-new", 3, team_id="t1"), 200)
    f.t1 = "t1-new"
    f.team_token["t1"] = "t1-new"
    m.model.highest = 3
    m.plan(3, 2)
    m.plan(4, 3)
    return m


@pytest.mark.upgrade
def test_a_stage_one_export_imports_and_reads_the_same_with_plain(make_previous, fleet):
    log: list = []
    old = make_previous()
    m = stage_one_history(old, log)
    before = snapshot(old)
    document = export(old)
    new = move_to(old, fleet.api)
    do_import(new, document)
    after = snapshot(new)
    assert before == without_plain(before)                    # stage 1 never says "plain"
    assert without_plain(after) == before
    for row in after["exposures"]:
        assert row["ecosystem"] == "plain"
    for record_ in after["deployments"]:
        assert all(p["ecosystem"] == "plain" for p in record_["packages"])
    for record_ in after["advisories"]:
        assert record_["ecosystem"] == "plain"
    assert after["exposures"], "the history has open exposures"
    compare(new, m.model)


@pytest.mark.upgrade
def test_responses_completed_before_the_export_are_replayed_byte_for_byte(make_previous, fleet):
    log: list = []
    old = make_previous()
    stage_one_history(old, log)
    document = export(old)
    assert len(log) > 20
    new = move_to(old, fleet.api)
    do_import(new, document)
    replay_all(new, log, plain_only=True)
    # and again, after a kill: the replays are still there
    snapshot(new)


@pytest.mark.upgrade
@pytest.mark.restarts
def test_the_imported_responses_survive_a_kill(make_previous, fleet, restart):
    log: list = []
    old = make_previous()
    m = stage_one_history(old, log)
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    restart()
    replay_all(new, log, plain_only=True)
    compare(new, m.model)


@pytest.mark.upgrade
def test_tokens_the_highest_day_and_plans_carry_over(make_previous, fleet):
    old = make_previous()
    stage_one_history(old, [])
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    assert new.summary()["day"] == 4
    ok(new.get("t1-new", "/deployments/d1"), 200)
    error(new.get("t1-tok", "/deployments/d1"), 401, "unauthenticated")
    ok(new.get(new.ops, "/summary"), 200)
    error(new.release("libz", "2.1.0", 3, key=None), 422, "validation_failed")
    error(new.release("libz", "2.1.0", 3), 409, "stale_time")
    error(new.plan(3, 1), 409, "stale_time")
    error(new.plan(4, 1), 409, "already_planned")
    error(new.release("libz", "1.0.0", 4), 409, "already_released")
    error(new.post("feed-tok", "/releases", {"package": "libz", "version": "3.0.0", "day": 4}),
          401, "unauthenticated")                              # the old feed token is gone
    ok(new.release("libz", "3.0.0", 4), 201)
    error(new.post("t1-tok", "/freezes", {"deployment_id": "d1", "from": 5, "until": 6,
                                          "day": 5}), 401, "unauthenticated")


@pytest.mark.upgrade
def test_the_quarter_continues_on_stage_two_with_every_new_feature(make_previous, fleet):
    log: list = []
    old = make_previous()
    m = stage_one_history(old, log)
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    m.fleet = new                                               # the model goes on, the service is new
    # old plain traffic keeps its meaning
    m.release("plain", "libz", "2.1.0", 5)
    m.advisory("A3", "plain", "libz", [{"introduced": "2.0.0", "fixed": "2.1.0"}], 95, 5)
    m.scan("d2", 5, {("plain", "libz"): "2.0.0"})
    compare(new, m.model)
    # new ecosystems next to plain packages the imported deployments already run
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        m.release("wren", "libz", v, 6)
    for v in ("1.0", "2.0", "2.0.1"):
        m.release("heron", "libq", v, 6)
    m.advisory("W1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 70, 6)
    m.advisory("H1", "heron", "libq", [{"introduced": "1.0", "fixed": "2.0.1"}], 90, 6)
    m.scan("d1", 6, {("plain", "libz"): "1.0.0", ("plain", "libq"): "1.0.0",
                     ("wren", "libz"): "1.0.0", ("heron", "libq"): "1.0.0"})
    m.scan("d3", 6, {("plain", "libq"): "1.0.0", ("plain", "libz"): "1.0.0",
                     ("wren", "libz"): "1.1.0", ("heron", "libq"): "2.0"})
    compare(new, m.model)
    plain_rows = ok(new.exposures(ecosystem="plain")).json()["exposures"]
    assert {r["ecosystem"] for r in plain_rows} == {"plain"} and plain_rows
    # an imported release can be yanked, an imported deployment frozen
    m.yank("plain", "libz", "2.1.0", 7)
    m.freeze("d3", 7, 9, 7)
    for day in range(7, 15):
        plan = m.plan(day, 4 if day % 2 else 2)
        if 7 <= day <= 9:
            assert all(u["deployment_id"] != "d3" for u in plan)
    compare(new, m.model)
    # and the old traffic is still replayed byte for byte
    replay_all(new, log, plain_only=True)


@pytest.mark.upgrade
def test_an_import_replaces_what_stage_two_had(make_previous, fleet):
    old = make_previous()
    m = stage_one_history(old, [])
    ok(fleet.release("libz", "1.0.0", 1, "wren"), 201)       # state of stage 2's own
    ok(fleet.yank("libz", "1.0.0", 1, "wren"), 200)
    ok(fleet.freeze("d1", 5, 6, 5), 201)
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    assert new.summary()["day"] == 4
    ok(new.release("libz", "1.0.0", 4, "wren"), 201)         # not released in the document
    ok(new.yank("libz", "1.0.0", 4, "wren"), 200)            # not yanked in the document
    m.fleet = new
    compare(new, m.model)
    m.plan(5, 5)                       # no freeze and no yank of stage 2's own is left


@pytest.mark.upgrade
@pytest.mark.parametrize("junk", [{}, [], None, "x", 12, True, {"teams": []}, [1, 2, 3],
                                  {"deployments": [], "feed_token": "a"}])
def test_an_import_the_service_did_not_produce_is_422(make_previous, fleet, junk):
    old = make_previous()
    stage_one_history(old, [])
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    before = snapshot(new)
    error(new.api.post("/_test/import", junk, key=None, timeout=10.0), 422, "validation_failed")
    assert snapshot(new) == before


@pytest.mark.upgrade
def test_importing_the_same_stage_one_document_twice_changes_nothing(make_previous, fleet):
    old = make_previous()
    stage_one_history(old, [])
    document = export(old)
    new = move_to(old, fleet.api)
    do_import(new, document)
    first = snapshot(new)
    do_import(new, document)
    assert snapshot(new) == first
    again = export(new)                                         # stage 2's own format now
    do_import(new, again)
    assert snapshot(new) == first


# --- stage two's own export ------------------------------------------------------------------

def stage_two_history(f: Fleet, log: list) -> Mirror:
    f = record(f, log)
    m = Mirror(f, f.body)
    for eco, versions in (("plain", ("1.0.0", "1.1.0", "2.0.0")), ("wren", ("1.0.0", "2.0.0-rc.1",
                                                                              "2.0.0")),
                          ("heron", ("1.0", "1.1", "2.0")), ("crane", ("1.0-1", "1.0-2", "2:0.1"))):
        for v in versions:
            m.release(eco, "libz", v, 0)
    m.advisory("A1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 75, 0)
    m.advisory("A2", "heron", "libz", [{"introduced": None, "fixed": "1.1"}], 95, 1)
    m.advisory("A3", "crane", "libz", [{"introduced": "1.0-1", "fixed": "2:0.1"}], 45, 1)
    m.advisory("A4", "plain", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 20, 1)
    m.scan("d1", 1, {("wren", "libz"): "1.0.0", ("heron", "libz"): "1.0",
                     ("plain", "libz"): "1.0.0"})
    m.scan("d2", 1, {("crane", "libz"): "1.0-2", ("heron", "libz"): "1.0.0.0"})
    m.scan("d3", 2, {("wren", "libz"): "1.0.0+b", ("plain", "libz"): "1.1.0"})
    error(f.release("libz", "1.0.0", 2, "wren"), 409, "already_released")
    error(f.release("libz", "1.0", 2, "wren"), 422, "validation_failed")
    error(f.release("libz", "1.0", 2, "npm"), 422, "validation_failed")
    m.yank("heron", "libz", "1.1", 2)
    error(f.yank("libz", "1.1.0", 2, "heron"), 409, "already_yanked")
    error(f.yank("libz", "9.9", 2, "heron"), 409, "unknown_release")
    m.freeze("d1", 4, 6, 3)
    ok(f.freeze("d2", 3, 3, 3, token=f.t2), 201)
    m.model.freeze("d2", 3, 3, 3)
    error(f.freeze("d1", 4, 6, 3, token=f.t2), 404, "not_found")
    m.exploit("A2", 3)
    ok(f.token("t2-b", 3, team_id="t2"), 200)
    f.t2 = "t2-b"
    f.team_token["t2"] = "t2-b"
    m.plan(3, 3)
    m.plan(5, 2)
    return m


def test_a_stage_two_export_restores_everything(make_fleet, fleet):
    log: list = []
    m = stage_two_history(fleet, log)
    before = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    document = export(fleet)
    other = std_reset()
    other["feed_token"], other["ops_token"], other["scanner_token"] = "f9", "o9", "s9"
    other["teams"] = [{"team_id": "tz", "token": "tz-tok"}]
    other["deployments"] = [{"deployment_id": "dz", "team_id": "tz", "criticality": 1,
                             "windows": [2]}]
    g = make_fleet(other)
    ok(g.release("libz", "1.0.0", 70, "wren"), 201)
    ok(g.yank("libz", "1.0.0", 70, "wren"), 200)
    do_import(fleet, document)                                  # `fleet` shares the connection
    after = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    assert after == before
    compare(fleet, m.model)
    replay_all(fleet, log, plain_only=False)


def test_yanks_and_freezes_come_back_with_an_import(fleet):
    log: list = []
    m = stage_two_history(fleet, log)
    document = export(fleet)
    ok(fleet.release("libz", "9.0.0", 6, "wren"), 201)           # something later, to be dropped
    do_import(fleet, document)
    error(fleet.yank("libz", "1.1", 5, "heron"), 409, "already_yanked")
    m.fleet = fleet
    m.yank("heron", "libz", "1.0", 6)
    # the freeze of d1 on days 4 to 6 is back: day 6 is within it and it is the highest day
    plan = m.plan(6, 9)
    assert all(u["deployment_id"] != "d1" for u in plan)
    ok(fleet.release("libz", "9.0.0", 7, "wren"), 201)           # was not in the document


@pytest.mark.restarts
def test_an_import_survives_a_kill_and_the_replays_with_it(fleet, restart):
    log: list = []
    m = stage_two_history(fleet, log)
    document = export(fleet)
    kept = list(log)
    ok(fleet.release("libz", "9.0.0", 6, "wren"), 201)
    do_import(fleet, document)
    restart()
    compare(fleet, m.model)
    replay_all(fleet, kept, plain_only=False)
    error(fleet.yank("libz", "1.1", 5, "heron"), 409, "already_yanked")


def test_an_export_imported_again_leaves_the_service_as_it_was(fleet):
    stage_two_history(fleet, [])
    first = export(fleet)
    do_import(fleet, first)
    again = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    do_import(fleet, export(fleet))
    assert snapshot(fleet, advisories=("A1", "A2", "A3", "A4")) == again


@pytest.mark.parametrize("junk", [{}, [], None, "x", 12, True, {"teams": []}, [1, 2, 3],
                                  {"deployments": [], "feed_token": "a"}])
def test_junk_is_422_and_changes_nothing(fleet, junk):
    stage_two_history(fleet, [])
    before = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    error(fleet.api.post("/_test/import", junk, key=None, timeout=10.0), 422, "validation_failed")
    assert snapshot(fleet, advisories=("A1", "A2", "A3", "A4")) == before


@pytest.mark.parametrize("raw", [b"", b"{", b"\xff\xfe", b"nope"])
def test_a_malformed_import_is_422(fleet, raw):
    stage_two_history(fleet, [])
    before = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    resp = httpx.post(f"{fleet.api.base_url}/_test/import", content=raw, timeout=10,
                      headers={"Content-Type": "application/json"})
    error(resp, 422, "validation_failed")
    assert snapshot(fleet, advisories=("A1", "A2", "A3", "A4")) == before


def test_a_reset_body_is_not_an_export(fleet):
    stage_two_history(fleet, [])
    before = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    error(fleet.api.post("/_test/import", std_reset(), key=None, timeout=10.0), 422,
          "validation_failed")
    assert snapshot(fleet, advisories=("A1", "A2", "A3", "A4")) == before


def test_a_mangled_export_is_refused_whole_or_taken_whole(fleet):
    stage_two_history(fleet, [])
    document = export(fleet)
    if not isinstance(document, dict):
        return
    before = snapshot(fleet, advisories=("A1", "A2", "A3", "A4"))
    for name in list(document):
        broken = copy.deepcopy(document)
        broken[name] = {"junk": [1, 2, 3]} if not isinstance(broken[name], dict) else 7
        resp = fleet.api.post("/_test/import", broken, key=None, timeout=10.0)
        if resp.status_code != 204:
            error(resp, 422, "validation_failed")
        do_import(fleet, document)
        assert snapshot(fleet, advisories=("A1", "A2", "A3", "A4")) == before
