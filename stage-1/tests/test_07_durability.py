"""Spec sections 2, 12, 13: restarts without warning, and state transfer.

Requirement groups:
  R2.restart   every response sent stays true after a SIGKILL; disk is kept
  R12.restart  a repeat is recognised after a restart
  R13.export   GET /_test/export and POST /_test/import restore the service
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import threading
import time

import httpx
import pytest

from api import error, new_key, ok
from conftest import std_reset

pytestmark = pytest.mark.restarts


def snapshot(f):
    """Everything a client can read, for before-and-after comparison."""
    out = {"summary": f.summary(), "exposures": f.all_exposures()}
    out["deployments"] = {d["deployment_id"]: f.deployment(d["deployment_id"])
                          for d in f.body["deployments"]}
    return out


def busy_fleet(f):
    """A fleet with every kind of state: releases, advisories, a flag, scans, a change, new
    tokens, a plan, and the highest day past the first plan."""
    keys = {}
    f.libz(("1.0.0", "1.1.0", "1.2.0", "1.3.0"))
    ok(f.release("libq", "2.0.0", 1), 201)
    keys["adv"] = new_key()
    keys["adv_first"] = ok(f.advisory("A1", severity=95, day=1, key=keys["adv"]), 201)
    ok(f.advisory("A2", severity=40, day=1, ranges=[{"introduced": "1.0.0", "fixed": "1.3.0"}]),
      201)
    keys["scan"] = new_key()
    keys["scan_first"] = ok(f.scan("d1", 2, {"libz": "1.0.0", "libq": "2.0.0"}, key=keys["scan"]),
                            200)
    ok(f.scan("d3", 2, {"libz": "1.2.0"}), 200)
    ok(f.exploit("A1", 3), 200)
    ok(f.change("d1", 3, criticality=4, windows=[1, 2]), 200)
    keys["token"] = new_key()
    keys["token_first"] = ok(f.token("feed-two", 4, role="feed", key=keys["token"]), 200)
    f.feed = "feed-two"
    ok(f.token("t2-two", 4, team_id="t2"), 200)
    f.team_token["t2"] = f.t2 = "t2-two"
    keys["plan"] = new_key()
    keys["plan_first"] = ok(f.plan(5, 2, key=keys["plan"]), 201)
    ok(f.release("libz", "1.4.0", 9), 201)
    return keys


def check_busy(f, keys, before):
    assert snapshot(f) == before
    # tokens: the new ones act, the old ones are gone and cannot be handed out again
    ok(f.get("t2-two", "/deployments/d2"), 200)
    error(f.get("t2-tok", "/deployments/d2"), 401, "unauthenticated")
    error(f.api.post("/releases", {"package": "libz", "version": "5.0.0", "day": 9},
                     token="feed-tok"), 401, "unauthenticated")
    error(f.token("feed-tok", 9, role="feed"), 409, "token_taken")
    error(f.token("feed-two", 9, role="feed"), 409, "token_taken")
    # the highest day, releases, advisories, the flag, and the one plan per day
    error(f.release("libz", "1.0.0", 9), 409, "already_released")
    error(f.release("libz", "6.0.0", 8), 409, "stale_time")
    error(f.advisory("A1", day=9), 409, "already_exists")
    error(f.exploit("A1", 9), 409, "already_exploited")
    assert f.advisory_record("A1")["exploited_day"] == 3
    error(f.plan(5, 2), 409, "stale_time")
    # idempotent repeats
    for name, call in (("adv", lambda: f.advisory("A1", severity=95, day=1, key=keys["adv"])),
                       ("scan", lambda: f.scan("d1", 2, {"libz": "1.0.0", "libq": "2.0.0"},
                                              key=keys["scan"])),
                       ("token", lambda: f.api.post(
                           "/tokens", {"role": "feed", "token": "feed-two", "day": 4},
                           token=f.ops, key=keys["token"])),
                       ("plan", lambda: f.plan(5, 2, key=keys["plan"]))):
        first = keys[name + "_first"]
        again = call()
        assert (again.status_code, again.json()) == (first.status_code, first.json()), name
    error(f.release("libz", "7.0.0", 9, key=keys["adv"]), 409, "idempotency_key_reuse")


def test_a_busy_service_survives_a_kill(fleet, restart):
    keys = busy_fleet(fleet)
    before = snapshot(fleet)
    restart()
    check_busy(fleet, keys, before)
    restart()
    check_busy(fleet, keys, before)


def test_the_service_keeps_working_after_a_kill(fleet, restart):
    """New work after a restart sees old state: an exposure opened before the kill closes
    with a scan after it, and its fix_by stays."""
    fleet.exposed(severity=80)
    restart()
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"]) == (0, 30)
    ok(fleet.scan("d1", 2, {"libz": "1.1.0"}), 200)
    assert fleet.all_exposures() == []
    restart()
    assert fleet.all_exposures() == []
    ok(fleet.scan("d1", 50, {"libz": "1.0.0"}), 200)
    restart()
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"], row["overdue"]) == (50, 80, False)


@pytest.mark.parametrize("round_", range(4))
def test_a_response_sent_just_before_a_kill_is_true_after_it(fleet, restart, round_):
    """Kill right after each answer: the answer must still be true."""
    ok(fleet.release("libz", "1.0.0", round_), 201)
    ok(fleet.advisory(f"A{round_}", day=round_), 201)
    ok(fleet.scan("d1", round_, {"libz": "1.0.0"}), 200)
    ok(fleet.change("d1", round_, criticality=1 + round_), 200)
    ok(fleet.plan(round_, 1), 201)
    restart()
    error(fleet.release("libz", "1.0.0", round_), 409, "already_released")
    error(fleet.advisory(f"A{round_}", day=round_), 409, "already_exists")
    d1 = fleet.deployment("d1")
    assert d1["last_scan_day"] == round_ and d1["criticality"] == 1 + round_
    error(fleet.plan(round_, 1), 409, "already_planned")


def test_writes_in_flight_when_the_kill_comes_are_all_true_or_never_acknowledged(
        fleet, restart, make_api):
    """Many releases are sent, the service is killed while they run; every release answered 201
    must exist afterwards."""
    acked, lock, local = [], threading.Lock(), threading.local()

    def send(i):
        if not hasattr(local, "api"):
            local.api = make_api(2.0)
        try:
            resp = local.api.post("/releases", {"package": "libz", "version": f"1.{i}.0",
                                                "day": 0}, token=fleet.feed)
        except httpx.HTTPError:
            return
        if resp.status_code == 201:
            with lock:
                acked.append(i)

    with cf.ThreadPoolExecutor(16) as pool:
        futures = [pool.submit(send, i) for i in range(400)]
        while sum(f.done() for f in futures) < 60:
            time.sleep(0.005)
        killer = pool.submit(restart)
        killer.result()
        for fut in futures:
            fut.result()
    assert acked, "nothing was acknowledged before the kill"
    lost = [i for i in acked
            if fleet.release("libz", f"1.{i}.0", 0).status_code != 409]
    assert lost == [], f"acknowledged releases lost by the kill: {lost[:10]}"


def test_a_scan_acknowledged_just_before_a_kill_is_exactly_what_runs_after(fleet, restart):
    fleet.libz()
    for day in range(5):
        packages = {"libz": ("1.0.0", "1.1.0", "1.2.0")[day % 3]}
        ok(fleet.scan("d1", day, packages), 200)
        if day in (1, 3):
            restart()
        d1 = fleet.deployment("d1")
        assert d1["packages"] == [{"package": "libz", "version": packages["libz"]}]
        assert d1["last_scan_day"] == day


# --- export and import ------------------------------------------------------------------------

def export(f):
    resp = f.api.get("/_test/export", timeout=10.0)
    ok(resp, 200)
    return resp.json()


def do_import(f, document, status=204):
    resp = f.api.post("/_test/import", document, key=None, timeout=10.0)
    assert resp.status_code == status, f"import -> {resp.status_code} {resp.text[:300]}"
    return resp


def test_export_import_restores_everything(fleet, make_fleet, base_url):
    keys = busy_fleet(fleet)
    before = snapshot(fleet)
    document = export(fleet)
    # replace the service with something unrelated, then bring the state back
    other = std_reset()
    other["feed_token"], other["ops_token"], other["scanner_token"] = "f9", "o9", "s9"
    other["teams"] = [{"team_id": "tz", "token": "tz-tok"}]
    other["deployments"] = [{"deployment_id": "dz", "team_id": "tz", "criticality": 1,
                             "windows": [2]}]
    g = make_fleet(other)
    ok(g.release("libz", "1.0.0", 70), 201)
    do_import(g, document)
    check_busy(fleet, keys, before)


def test_import_after_restart_and_export_after_import(fleet, restart):
    keys = busy_fleet(fleet)
    before = snapshot(fleet)
    first = export(fleet)
    restart()
    do_import(fleet, first)
    check_busy(fleet, keys, before)
    second = export(fleet)
    do_import(fleet, second)
    check_busy(fleet, keys, before)


def test_an_imported_service_behaves_like_the_exporting_one(fleet, make_fleet):
    """Continue the same traffic on the original and on a copy; the answers are the same."""
    busy_fleet(fleet)
    document = export(fleet)
    plan_before = ok(fleet.plan(12, 5), 201).json()
    rows_before = fleet.all_exposures()
    summary_before = fleet.summary()
    do_import(fleet, document)
    assert ok(fleet.plan(12, 5), 201).json() == plan_before
    assert fleet.all_exposures() == rows_before
    assert fleet.summary() == summary_before


def test_import_replaces_state_it_does_not_merge(fleet):
    ok(fleet.release("libz", "1.0.0", 3), 201)
    document = export(fleet)
    ok(fleet.release("libz", "1.1.0", 8), 201)
    ok(fleet.advisory("A1", day=9), 201)
    do_import(fleet, document)
    assert fleet.summary()["day"] == 3
    ok(fleet.release("libz", "1.1.0", 3), 201)               # not released in the document
    ok(fleet.advisory("A1", day=3), 201)                     # not in the document


def test_export_of_a_fresh_service_imports(fleet):
    document = export(fleet)
    ok(fleet.release("libz", "1.0.0", 9), 201)
    do_import(fleet, document)
    assert fleet.summary()["day"] == 0
    ok(fleet.release("libz", "1.0.0", 0), 201)


@pytest.mark.parametrize("junk", [{}, [], None, "x", 12, True, {"teams": []}, [1, 2, 3],
                                  {"deployments": [], "feed_token": "a"}])
def test_an_import_the_service_did_not_produce_is_422_and_changes_nothing(fleet, junk):
    fleet.exposed()
    before = snapshot(fleet)
    resp = fleet.api.post("/_test/import", junk, key=None, timeout=10.0)
    error(resp, 422, "validation_failed")
    assert snapshot(fleet) == before
    ok(fleet.get(fleet.ops, "/summary"), 200)


def test_a_reset_body_is_not_an_export(fleet):
    fleet.exposed()
    before = snapshot(fleet)
    error(fleet.api.post("/_test/import", std_reset(), key=None, timeout=10.0), 422,
          "validation_failed")
    assert snapshot(fleet) == before


@pytest.mark.parametrize("raw", [b"", b"{", b"\xff\xfe", b"nope"])
def test_a_malformed_import_is_422(fleet, raw):
    fleet.exposed()
    before = snapshot(fleet)
    resp = httpx.post(f"{fleet.api.base_url}/_test/import", content=raw, timeout=10,
                      headers={"Content-Type": "application/json"})
    error(resp, 422, "validation_failed")
    assert snapshot(fleet) == before


def test_a_mangled_export_changes_nothing_when_refused(fleet):
    """A document with its top-level values replaced by junk is refused; whatever the service
    decides, it must either import the whole of it or leave the state as it was."""
    fleet.exposed()
    document = export(fleet)
    if not isinstance(document, dict):
        return                  # the export's format is the service's own: nothing to mangle
    before = snapshot(fleet)
    for name in list(document):
        broken = copy.deepcopy(document)
        broken[name] = {"junk": [1, 2, 3]} if not isinstance(broken[name], dict) else 7
        resp = fleet.api.post("/_test/import", broken, key=None, timeout=10.0)
        if resp.status_code != 204:
            error(resp, 422, "validation_failed")
        do_import(fleet, document)
        assert snapshot(fleet) == before
