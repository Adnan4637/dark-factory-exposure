"""Spec sections 5 to 9 and 11: releases, advisories, scans, changes, tokens, exposures, summary.

Requirement groups:
  R5.tokens     POST /tokens: body shape, 404, 409 token_taken, old token unknown, no echo
  R6.releases   201 body, 409 already_released, package exists once released
  R7.advisories 201 body, 409 already_exists, exploited, 409 already_exploited, GET
  R8.scans      scan replaces the list, last_scan_day, package order, rule 1
  R8.changes    new criticality/windows from the change's day, fix_by unchanged
  R9.exposures  open/close/reopen, fix_by bands, exploited, overdue, listing, paging, scope
  R11.summary   weights and the fleet summary
"""
from __future__ import annotations

import pytest

from api import error, ok, subset
from conftest import std_reset

# --- releases -------------------------------------------------------------------------------


def test_release_response_body(fleet):
    resp = ok(fleet.release("libz", "1.2.0", 4), 201).json()
    assert resp == {"release": {"package": "libz", "version": "1.2.0", "day": 4}}


def test_same_package_and_version_is_already_released_but_other_pairs_are_fine(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    error(fleet.release("libz", "1.0.0", 0), 409, "already_released")
    error(fleet.release("libz", "1.0.0", 5), 409, "already_released")
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.release("libz", "1.0.1", 0), 201)
    ok(fleet.release("libz", "1.0.10", 0), 201)


def test_releases_may_come_in_any_version_order(fleet):
    for v in ("2.0.0", "1.0.0", "1.5.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.5.0"}), 200)


def test_a_package_exists_once_it_has_a_release(fleet):
    error(fleet.scan("d1", 0, {"libz": "1.0.0"}), 409, "unknown_release")
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    error(fleet.scan("d1", 0, {"libz": "1.0.1"}), 409, "unknown_release")
    error(fleet.scan("d1", 0, {"libq": "1.0.0"}), 409, "unknown_release")


# --- advisories -----------------------------------------------------------------------------

def test_advisory_response_body_and_read(fleet):
    ranges = [{"introduced": "1.0.0", "fixed": "1.2.0"}, {"introduced": None, "fixed": "0.5.0"}]
    resp = ok(fleet.advisory("A1", "libz", 3, ranges, 75, 120), 201).json()
    want = {"advisory": {"advisory_id": "A1", "package": "libz", "ranges": ranges,
                         "severity": 75, "likelihood": 120, "published_day": 3,
                         "exploited_day": None}}
    assert subset(resp, want) == want
    assert subset(ok(fleet.get(fleet.ops, "/advisories/A1")).json(), want) == want


def test_duplicate_advisory_id_is_409_already_exists_and_changes_nothing(fleet):
    ok(fleet.advisory("A1", severity=10), 201)
    error(fleet.advisory("A1", severity=99, package="other"), 409, "already_exists")
    got = fleet.advisory_record("A1")
    assert (got["severity"], got["package"]) == (10, "libz")


def test_exploited_flag(fleet):
    ok(fleet.advisory("A1"), 201)
    body = ok(fleet.exploit("A1", 9), 200).json()
    assert body["advisory"]["exploited_day"] == 9 and body["advisory"]["advisory_id"] == "A1"
    assert body["advisory"]["published_day"] == 0
    error(fleet.exploit("A1", 12), 409, "already_exploited")
    assert fleet.advisory_record("A1")["exploited_day"] == 9
    error(fleet.exploit("nope", 12), 404, "not_found")


def test_advisory_read_by_ops_only(fleet):
    ok(fleet.advisory("A1"), 201)
    error(fleet.get(fleet.t1, "/advisories/A1"), 403, "forbidden")
    error(fleet.get(fleet.feed, "/advisories/A1"), 403, "forbidden")
    error(fleet.get(fleet.scanner, "/advisories/A1"), 403, "forbidden")
    error(fleet.get(fleet.ops, "/advisories/A2"), 404, "not_found")


def test_an_advisory_published_for_software_already_running_opens_exposures_that_day(fleet):
    fleet.libz()
    ok(fleet.scan("d1", 2, {"libz": "1.0.0"}), 200)
    ok(fleet.scan("d2", 2, {"libz": "1.1.0"}), 200)
    ok(fleet.advisory("A1", day=6, severity=40), 201)
    rows = fleet.all_exposures()
    assert [(r["deployment_id"], r["opened_day"], r["fix_by"]) for r in rows] == [("d1", 6, 96)]


# --- scans and deployments ------------------------------------------------------------------

def test_scan_response_and_record(fleet):
    fleet.libz()
    ok(fleet.release("zlib", "2.0.0", 0), 201)
    got = ok(fleet.scan("d1", 4, {"zlib": "2.0.0", "libz": "1.0.0"}), 200).json()["deployment"]
    want = {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3],
            "packages": [{"package": "libz", "version": "1.0.0"},
                         {"package": "zlib", "version": "2.0.0"}], "last_scan_day": 4}
    assert subset(got, want) == want
    assert fleet.deployment("d1") == got or subset(fleet.deployment("d1"), want) == want
    assert subset(fleet.deployment("d1", token=fleet.t1), want) == want


def test_packages_are_in_package_order_as_strings(fleet):
    names = ["zlib", "0lib", "alpha", "a-b", "a0", "b", "a", "10x", "9x"]
    for n in names:
        ok(fleet.release(n, "1.0.0", 0), 201)
    ok(fleet.scan("d1", 0, {n: "1.0.0" for n in names}), 200)
    got = [p["package"] for p in fleet.deployment("d1")["packages"]]
    assert got == sorted(names)


def test_a_scan_replaces_everything_and_an_empty_list_means_nothing_runs(fleet):
    fleet.libz()
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.scan("d1", 1, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    ok(fleet.scan("d1", 2, {"libq": "1.0.0"}), 200)
    d1 = fleet.deployment("d1")
    assert d1["packages"] == [{"package": "libq", "version": "1.0.0"}] and d1["last_scan_day"] == 2
    ok(fleet.scan("d1", 3, []), 200)
    d1 = fleet.deployment("d1")
    assert d1["packages"] == [] and d1["last_scan_day"] == 3


def test_last_scan_day_is_null_before_the_first_scan_and_per_deployment(fleet):
    fleet.libz()
    assert fleet.deployment("d1")["last_scan_day"] is None
    ok(fleet.scan("d1", 5, {"libz": "1.0.0"}), 200)
    assert fleet.deployment("d1")["last_scan_day"] == 5
    assert fleet.deployment("d2")["last_scan_day"] is None


def test_scans_of_the_same_day_last_one_wins(fleet):
    fleet.libz()
    ok(fleet.scan("d1", 5, {"libz": "1.0.0"}), 200)
    ok(fleet.scan("d1", 5, {"libz": "1.1.0"}), 200)
    assert fleet.deployment("d1")["packages"] == [{"package": "libz", "version": "1.1.0"}]


def test_thirty_packages_per_deployment(fleet):
    names = [f"p{i:02}" for i in range(30)]
    for n in names:
        ok(fleet.release(n, "1.0.0", 0), 201)
    got = ok(fleet.scan("d1", 0, {n: "1.0.0" for n in names}), 200).json()["deployment"]
    assert [p["package"] for p in got["packages"]] == names


def test_only_a_scan_changes_what_runs(fleet):
    """Rule 1: a plan, a change and an advisory leave a deployment's packages alone."""
    fleet.exposed()
    before = fleet.deployment("d1")["packages"]
    ok(fleet.plan(0, 5), 201)
    ok(fleet.change("d1", 1, criticality=5, windows=[2]), 200)
    ok(fleet.advisory("A2", day=2, ranges=[{"introduced": None, "fixed": None}]), 201)
    ok(fleet.exploit("A1", 3), 200)
    assert fleet.deployment("d1")["packages"] == before
    assert fleet.deployment("d1")["last_scan_day"] == 0


def test_deployment_reads_team_scope(fleet):
    fleet.exposed()
    assert fleet.deployment("d1", token=fleet.t1)["deployment_id"] == "d1"
    error(fleet.get(fleet.t2, "/deployments/d1"), 404, "not_found")
    error(fleet.get(fleet.scanner, "/deployments/d1"), 403, "forbidden")
    error(fleet.get(fleet.feed, "/deployments/d1"), 403, "forbidden")


# --- changes --------------------------------------------------------------------------------

def test_change_response_and_effect_on_the_record(fleet):
    got = ok(fleet.change("d1", 4, criticality=5), 200).json()["deployment"]
    assert (got["criticality"], got["windows"]) == (5, [0, 3])
    got = ok(fleet.change("d1", 4, windows=[2, 6]), 200).json()["deployment"]
    assert (got["criticality"], got["windows"]) == (5, [2, 6])
    got = ok(fleet.change("d1", 5, criticality=1, windows=[1]), 200).json()["deployment"]
    assert (got["criticality"], got["windows"]) == (1, [1])
    assert subset(fleet.deployment("d1", token=fleet.t1), {"criticality": 1, "windows": [1]}) == {
        "criticality": 1, "windows": [1]}
    assert fleet.deployment("d2")["criticality"] == 5


def test_a_change_does_not_move_an_open_exposures_fix_by_and_moves_the_weight(fleet):
    fleet.exposed(severity=80)                      # d1, criticality 3, fix_by 30
    assert fleet.summary()["risk"] == 3 * 80
    ok(fleet.change("d1", 10, criticality=5), 200)
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"]) == (0, 30)
    assert fleet.summary()["risk"] == 5 * 80
    ok(fleet.change("d1", 11, criticality=1, windows=[4]), 200)
    assert fleet.all_exposures()[0]["fix_by"] == 30
    assert fleet.summary()["risk"] == 1 * 80


def test_change_of_an_unknown_deployment_is_404(fleet):
    error(fleet.change("nope", 1, criticality=2), 404, "not_found")


# --- exposures ------------------------------------------------------------------------------

def test_exposure_row_shape_and_values(fleet):
    fleet.exposed(severity=75)
    want = {"deployment_id": "d1", "advisory_id": "A1", "package": "libz", "version": "1.0.0",
            "opened_day": 0, "fix_by": 30, "exploited": False, "overdue": False}
    body = ok(fleet.exposures()).json()
    assert body["has_more"] is False and len(body["exposures"]) == 1
    assert subset(body["exposures"][0], want) == want


@pytest.mark.parametrize("severity,days", [(100, 7), (95, 7), (90, 7), (89, 30), (75, 30),
                                           (70, 30), (69, 90), (50, 90), (40, 90), (39, 180),
                                           (10, 180), (0, 180)])
def test_fix_by_bands(fleet, severity, days):
    fleet.libz(day=2)
    ok(fleet.advisory("A1", day=2, severity=severity), 201)
    ok(fleet.scan("d1", 2, {"libz": "1.0.0"}), 200)
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"]) == (2, 2 + days)


def test_range_boundaries(fleet):
    for v in ("0.9.0", "1.0.0", "1.1.0", "1.1.1", "2.0.0", "3.0.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"}]), 201)
    expect = {"0.9.0": False, "1.0.0": True, "1.1.0": True, "1.1.1": True, "2.0.0": False,
              "3.0.0": False}
    for v, exposed in expect.items():
        ok(fleet.scan("d1", 0, {"libz": v}), 200)
        assert bool(fleet.all_exposures()) == exposed, v


def test_open_ended_and_multiple_ranges(fleet):
    for v in ("0.1.0", "1.0.0", "2.0.0", "3.0.0", "4.0.0", "5.0.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("OPEN-LOW", ranges=[{"introduced": None, "fixed": "1.0.0"}]), 201)
    ok(fleet.advisory("OPEN-HIGH", ranges=[{"introduced": "4.0.0", "fixed": None}]), 201)
    ok(fleet.advisory("TWO", ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"},
                                     {"introduced": "3.0.0", "fixed": "4.0.0"}]), 201)
    ok(fleet.advisory("ALL", ranges=[{"introduced": None, "fixed": None}]), 201)
    expect = {"0.1.0": {"ALL", "OPEN-LOW"}, "1.0.0": {"ALL", "TWO"}, "2.0.0": {"ALL"},
              "3.0.0": {"ALL", "TWO"}, "4.0.0": {"ALL", "OPEN-HIGH"},
              "5.0.0": {"ALL", "OPEN-HIGH"}}
    for v, ids in expect.items():
        ok(fleet.scan("d1", 0, {"libz": v}), 200)
        assert {r["advisory_id"] for r in fleet.all_exposures()} == ids, v


def test_advisories_for_other_packages_do_not_apply(fleet):
    fleet.libz()
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.advisory("A1", package="libq", ranges=[{"introduced": None, "fixed": None}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    assert fleet.all_exposures() == []
    ok(fleet.scan("d1", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    assert [(r["package"], r["advisory_id"]) for r in fleet.all_exposures()] == [("libq", "A1")]


def test_several_advisories_and_packages_make_several_exposures(fleet):
    fleet.libz()
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.advisory("A2", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}]), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": None, "fixed": "1.1.0"}]), 201)
    ok(fleet.advisory("B1", package="libq", ranges=[{"introduced": None, "fixed": None}]), 201)
    ok(fleet.scan("d2", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    assert [(r["deployment_id"], r["advisory_id"]) for r in fleet.all_exposures()] == [
        ("d2", "A1"), ("d2", "A2"), ("d2", "B1")]


def test_a_rescan_that_changes_nothing_keeps_the_exposure(fleet):
    fleet.exposed(severity=95)
    ok(fleet.scan("d1", 5, {"libz": "1.0.0"}), 200)
    ok(fleet.scan("d1", 20, {"libz": "1.0.0"}), 200)
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"], row["overdue"]) == (0, 7, True)


def test_a_new_version_still_inside_a_range_is_the_same_exposure(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.3.0"}], severity=80), 201)
    ok(fleet.scan("d1", 1, {"libz": "1.0.0"}), 200)
    ok(fleet.scan("d1", 6, {"libz": "1.2.0"}), 200)
    row = fleet.all_exposures()[0]
    assert (row["version"], row["opened_day"], row["fix_by"]) == ("1.2.0", 1, 31)


def test_an_exposure_that_closes_and_holds_again_is_a_new_one(fleet):
    fleet.exposed(severity=80)                         # opened day 0, fix_by 30
    ok(fleet.scan("d1", 10, {"libz": "1.1.0"}), 200)
    assert fleet.all_exposures() == []
    ok(fleet.scan("d1", 40, {"libz": "1.0.0"}), 200)
    row = fleet.all_exposures()[0]
    assert (row["opened_day"], row["fix_by"], row["overdue"]) == (40, 70, False)


def test_an_empty_scan_closes_exposures(fleet):
    fleet.exposed()
    ok(fleet.scan("d1", 1, []), 200)
    assert fleet.all_exposures() == []
    assert fleet.summary()["open_exposures"] == 0


def test_exploited_flag_shows_on_exposures_and_summary(fleet):
    fleet.exposed()
    ok(fleet.advisory("A2", ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}]), 201)
    assert not any(r["exploited"] for r in fleet.all_exposures())
    ok(fleet.exploit("A2", 3), 200)
    rows = {r["advisory_id"]: r for r in fleet.all_exposures()}
    assert rows["A1"]["exploited"] is False and rows["A2"]["exploited"] is True
    assert fleet.summary()["exploited_open"] == 1 and fleet.summary()["open_exposures"] == 2


def test_listing_order_is_by_deployment_then_advisory_as_strings(make_fleet):
    body = std_reset()
    ids = ["d10", "d2", "d1", "D1", "d-1", "d_1", "d.1", "d:1", "d1a"]
    body["deployments"] = [{"deployment_id": i, "team_id": "t1", "criticality": 2,
                            "windows": [0]} for i in ids]
    f = make_fleet(body)
    f.libz()
    adv = ["A10", "A2", "A1", "a1", "A_1", "A-1", "A.1", "A:1", "B"]
    for a in adv:
        ok(f.advisory(a, ranges=[{"introduced": None, "fixed": None}]), 201)
    for d in ids:
        ok(f.scan(d, 0, {"libz": "1.0.0"}), 200)
    got = [(r["deployment_id"], r["advisory_id"]) for r in f.all_exposures()]
    assert got == sorted((d, a) for d in ids for a in adv)
    assert len(got) == len(ids) * len(adv)


def test_paging(make_fleet):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i:02}", "team_id": "t1" if i % 2 else "t2",
                            "criticality": 2, "windows": [0]} for i in range(12)]
    f = make_fleet(body)
    f.libz()
    for a in ("A1", "A2", "A3"):
        ok(f.advisory(a, ranges=[{"introduced": None, "fixed": "1.1.0"}]), 201)
    for d in body["deployments"]:
        ok(f.scan(d["deployment_id"], 0, {"libz": "1.0.0"}), 200)
    everything = f.all_exposures()
    assert len(everything) == 36
    # pages of 7 cover everything exactly once, in order
    seen, after = [], None
    for _ in range(20):
        params = {"limit": 7, **({"after": after} if after else {})}
        page = ok(f.exposures(**params)).json()
        seen += page["exposures"]
        assert len(page["exposures"]) <= 7
        if not page["has_more"]:
            break
        assert len(page["exposures"]) == 7
        last = page["exposures"][-1]
        after = f"{last['deployment_id']}/{last['advisory_id']}"
    assert seen == everything
    # has_more is exact: a page that ends exactly at the end has no more
    page = ok(f.exposures(limit=36)).json()
    assert len(page["exposures"]) == 36 and page["has_more"] is False
    page = ok(f.exposures(limit=35)).json()
    assert len(page["exposures"]) == 35 and page["has_more"] is True
    # default limit is 100, the maximum 500
    assert ok(f.exposures()).json()["has_more"] is False
    # after: the list continues with what sorts after it, also for a pair that is not open
    page = ok(f.exposures(after="d03/A2")).json()["exposures"]
    assert [(r["deployment_id"], r["advisory_id"]) for r in page][0] == ("d03", "A3")
    page = ok(f.exposures(after="d03/A15")).json()["exposures"]
    assert [(r["deployment_id"], r["advisory_id"]) for r in page][0] == ("d03", "A2")
    assert ok(f.exposures(after="d11/A3")).json() == {"exposures": [], "has_more": False}
    assert ok(f.exposures(after="zz/zz")).json() == {"exposures": [], "has_more": False}
    # deployment_id filter, with paging inside it
    part = ok(f.exposures(deployment_id="d05", limit=2)).json()
    assert [r["advisory_id"] for r in part["exposures"]] == ["A1", "A2"] and part["has_more"]
    part = ok(f.exposures(deployment_id="d05", limit=2, after="d05/A2")).json()
    assert [r["advisory_id"] for r in part["exposures"]] == ["A3"] and not part["has_more"]
    # a team sees only its own deployments' exposures; has_more counts only those
    mine = f.all_exposures(token=f.t1)
    assert {r["deployment_id"] for r in mine} == {d["deployment_id"] for d in body["deployments"]
                                                  if d["team_id"] == "t1"}
    assert len(mine) == 18
    page = ok(f.exposures(f.t1, limit=18)).json()
    assert len(page["exposures"]) == 18 and page["has_more"] is False
    page = ok(f.exposures(f.t1, limit=17)).json()
    assert len(page["exposures"]) == 17 and page["has_more"] is True


def test_default_limit_is_100(make_fleet):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i:03}", "team_id": "t1", "criticality": 2,
                            "windows": [0]} for i in range(120)]
    f = make_fleet(body)
    f.libz()
    ok(f.advisory("A1", ranges=[{"introduced": None, "fixed": None}]), 201)
    for d in body["deployments"]:
        ok(f.scan(d["deployment_id"], 0, {"libz": "1.0.0"}), 200)
    page = ok(f.exposures()).json()
    assert len(page["exposures"]) == 100 and page["has_more"] is True
    page = ok(f.exposures(limit=500)).json()
    assert len(page["exposures"]) == 120 and page["has_more"] is False


def test_exposure_scoping_and_filters(fleet):
    fleet.libz()
    ok(fleet.advisory("A1", ranges=[{"introduced": None, "fixed": None}]), 201)
    for d in ("d1", "d2", "d3"):
        ok(fleet.scan(d, 0, {"libz": "1.0.0"}), 200)
    assert [r["deployment_id"] for r in fleet.all_exposures()] == ["d1", "d2", "d3"]
    assert [r["deployment_id"] for r in fleet.all_exposures(token=fleet.t1)] == ["d1", "d3"]
    assert [r["deployment_id"] for r in fleet.all_exposures(token=fleet.t2)] == ["d2"]
    assert [r["deployment_id"] for r in fleet.all_exposures(deployment_id="d2")] == ["d2"]
    assert [r["deployment_id"] for r in fleet.all_exposures(token=fleet.t1, deployment_id="d3")
            ] == ["d3"]
    # unknown, or another team's, deployment_id is 404 not_found
    error(fleet.exposures(deployment_id="nope"), 404, "not_found")
    error(fleet.exposures(fleet.t1, deployment_id="d2"), 404, "not_found")
    error(fleet.exposures(fleet.t2, deployment_id="d1"), 404, "not_found")
    error(fleet.exposures(fleet.t2, deployment_id="nope"), 404, "not_found")
    # a deployment with no exposure is an empty page, not an error
    ok(fleet.scan("d3", 1, []), 200)
    assert fleet.exposures(deployment_id="d3").json() == {"exposures": [], "has_more": False}


# --- summary --------------------------------------------------------------------------------

def test_summary_of_an_empty_fleet(fleet):
    assert fleet.summary() == {"day": 0, "open_exposures": 0, "overdue": 0, "exploited_open": 0,
                               "risk": 0}


def test_weight_is_criticality_times_severity_with_exploited_and_overdue_factors(fleet):
    """d1 has criticality 3. Severity 80 gives fix_by day 30."""
    fleet.exposed(severity=80)
    assert fleet.summary() == {"day": 0, "open_exposures": 1, "overdue": 0, "exploited_open": 0,
                               "risk": 3 * 80}
    ok(fleet.exploit("A1", 5), 200)
    assert fleet.summary()["risk"] == 3 * 80 * 10 and fleet.summary()["day"] == 5
    ok(fleet.release("libz", "1.3.0", 30), 201)                  # day 30 is not > 30
    assert fleet.summary()["risk"] == 3 * 80 * 10 and fleet.summary()["overdue"] == 0
    ok(fleet.release("libz", "1.3.1", 31), 201)
    assert fleet.summary() == {"day": 31, "open_exposures": 1, "overdue": 1, "exploited_open": 1,
                               "risk": 3 * 80 * 10 * 5}


def test_overdue_without_exploited_and_exploited_flag_in_the_future_of_the_flag_request(fleet):
    fleet.exposed(severity=95)                                 # fix_by 7
    ok(fleet.release("libz", "1.3.0", 8), 201)
    assert fleet.summary()["risk"] == 3 * 95 * 5
    ok(fleet.exploit("A1", 8), 200)
    assert fleet.summary()["risk"] == 3 * 95 * 5 * 10


def test_risk_sums_over_several_exposures_and_deployments(fleet):
    fleet.libz()
    ok(fleet.advisory("A1", severity=80, ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    ok(fleet.advisory("A2", severity=10, ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)       # crit 3: A1, A2
    ok(fleet.scan("d2", 0, {"libz": "1.1.0"}), 200)       # crit 5: A2
    ok(fleet.scan("d3", 0, {"libz": "1.2.0"}), 200)       # none
    s = fleet.summary()
    assert s["open_exposures"] == 3 and s["risk"] == 3 * 80 + 3 * 10 + 5 * 10


def test_summary_is_ops_only(fleet):
    for token in (fleet.t1, fleet.feed, fleet.scanner):
        error(fleet.get(token, "/summary"), 403, "forbidden")


def test_a_closed_exposure_has_no_weight_and_summary_counts_only_open_ones(fleet):
    fleet.exposed(severity=60)
    ok(fleet.scan("d1", 3, {"libz": "1.2.0"}), 200)
    assert fleet.summary() == {"day": 3, "open_exposures": 0, "overdue": 0, "exploited_open": 0,
                               "risk": 0}


# --- tokens ---------------------------------------------------------------------------------

def test_a_team_token_replaces_the_teams_old_token(fleet):
    resp = ok(fleet.token("t1-new", day=12, team_id="t1"), 200)
    assert resp.json() == {"token": {"team_id": "t1", "day": 12}}
    assert "t1-new" not in resp.text
    error(fleet.get("t1-tok", "/deployments/d1"), 401, "unauthenticated")
    ok(fleet.get("t1-new", "/deployments/d1"), 200)
    error(fleet.get("t1-new", "/deployments/d2"), 404, "not_found")
    ok(fleet.get("t2-tok", "/deployments/d2"), 200)      # the other team is unaffected


@pytest.mark.parametrize("role,attr", [("feed", "feed"), ("scanner", "scanner")])
def test_a_role_token_replaces_the_callers_old_token(fleet, role, attr):
    resp = ok(fleet.token(f"{role}-new", day=2, role=role), 200)
    body = resp.json()
    assert body["token"]["day"] == 2 and f"{role}-new" not in resp.text
    old = getattr(fleet, attr)
    if role == "feed":
        error(fleet.api.post("/releases", {"package": "a", "version": "1.0.0", "day": 2},
                             token=old), 401, "unauthenticated")
        ok(fleet.api.post("/releases", {"package": "a", "version": "1.0.0", "day": 2},
                          token="feed-new"), 201)
    else:
        fleet.libz(day=2)
        error(fleet.api.post("/deployments/d1/scans", {"day": 2, "packages": []}, token=old),
              401, "unauthenticated")
        ok(fleet.api.post("/deployments/d1/scans", {"day": 2, "packages": []},
                          token="scanner-new"), 200)


def test_ops_token_is_not_replaceable_through_tokens(fleet):
    error(fleet.token("o2", day=0, role="ops"), 422, "validation_failed")
    ok(fleet.get(fleet.ops, "/summary"), 200)


def test_unknown_team_is_404(fleet):
    error(fleet.token("x", day=0, team_id="ghost"), 404, "not_found")


@pytest.mark.parametrize("taken", ["feed-tok", "scan-tok", "ops-tok", "t1-tok", "t2-tok"])
def test_a_token_any_caller_holds_is_409_token_taken(fleet, taken):
    error(fleet.token(taken, day=0, team_id="t1"), 409, "token_taken")
    error(fleet.token(taken, day=0, role="feed"), 409, "token_taken")
    error(fleet.token(taken, day=0, role="scanner"), 409, "token_taken")
    ok(fleet.get(fleet.ops, "/summary"), 200)


def test_a_token_any_caller_has_held_is_409_token_taken_for_ever(fleet):
    ok(fleet.token("t1-b", day=1, team_id="t1"), 200)
    error(fleet.token("t1-tok", day=1, team_id="t1"), 409, "token_taken")       # its own old one
    error(fleet.token("t1-tok", day=1, team_id="t2"), 409, "token_taken")       # another's
    error(fleet.token("t1-b", day=1, team_id="t1"), 409, "token_taken")         # its current one
    ok(fleet.token("t1-c", day=2, team_id="t1"), 200)
    error(fleet.token("t1-b", day=3, role="feed"), 409, "token_taken")
    error(fleet.api.get("/summary", token="t1-tok"), 401, "unauthenticated")
    ok(fleet.get("t1-c", "/deployments/d1"), 200)


def test_rotating_one_caller_repeatedly(fleet):
    for i in range(5):
        ok(fleet.token(f"scan-{i}", day=i, role="scanner"), 200)
    fleet.libz(day=4)
    ok(fleet.api.post("/deployments/d1/scans", {"day": 5, "packages": []}, token="scan-4"), 200)
    for old in ["scan-tok", "scan-0", "scan-3"]:
        error(fleet.api.post("/deployments/d1/scans", {"day": 5, "packages": []}, token=old),
              401, "unauthenticated")
