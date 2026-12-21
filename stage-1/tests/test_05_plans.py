"""Spec section 10 and section 1 rules 3 and 4: what a plan may and must contain.

Requirement groups:
  R10.shape     201, echo of day and slots, 409 already_planned, one plan per day
  R1.rule3      windows, packages run, released and newer versions, slots, one per pair
  R1.rule4      fewer than `slots` upgrades only when nothing more would close an exposure
  R10.close     an upgrade closes an exposure when the advisory's ranges do not contain it
  R14.order     with slots to spare for only some exposures, the heavier ones go first
A plan that is better than the section 14 policy may differ from it, so these checks test the
rules and not the policy's own choices, except where an alternative cannot be better.
"""
from __future__ import annotations

import pytest

from api import error, ok
from conftest import std_reset
from model import Model, inside, vkey


def model_of(fleet) -> Model:
    """A model of what the service has been told, read back from the service."""
    m = Model(fleet.body)
    for d in fleet.body["deployments"]:
        row = fleet.deployment(d["deployment_id"])
        m.deployments[d["deployment_id"]].update(criticality=row["criticality"],
                                                 windows=row["windows"])
        m.reported[d["deployment_id"]] = {p["package"]: p["version"] for p in row["packages"]}
    return m


def check_plan(fleet, m: Model, day: int, slots: int):
    """Ask for a plan and hold it to rules 3 and 4 against the exposures the service lists."""
    plan = ok(fleet.plan(day, slots), 201).json()["plan"]
    assert plan["day"] == day and plan["slots"] == slots
    # open exposures as the service lists them, as the model's view
    for row in fleet.all_exposures():
        m.open[row["deployment_id"]][row["advisory_id"]] = {
            "package": row["package"], "version": row["version"], "opened_day": row["opened_day"]}
    for advisory in m.advisories.values():
        advisory.setdefault("exploited_day", None)
    assert m.violations(day, slots, plan["upgrades"]) == [], plan
    return plan["upgrades"]


# --- shape ----------------------------------------------------------------------------------

def test_plan_response_shape(fleet):
    fleet.exposed()
    body = ok(fleet.plan(0, 12), 201).json()
    assert set(body) == {"plan"}
    plan = body["plan"]
    assert plan["day"] == 0 and plan["slots"] == 12
    assert plan["upgrades"] == [{"deployment_id": "d1", "package": "libz", "version": "1.1.0"}] \
        or plan["upgrades"] == [{"deployment_id": "d1", "package": "libz", "version": "1.2.0"}]


def test_one_plan_per_day(fleet):
    ok(fleet.plan(4, 1), 201)
    error(fleet.plan(4, 1), 409, "already_planned")
    error(fleet.plan(4, 9), 409, "already_planned")
    ok(fleet.plan(5, 1), 201)
    error(fleet.plan(5, 2), 409, "already_planned")
    error(fleet.plan(4, 1), 409, "stale_time")          # stale beats already_planned


def test_a_plan_does_not_change_what_runs_or_what_is_exposed(fleet):
    fleet.exposed()
    rows = fleet.all_exposures()
    summary = fleet.summary()
    ok(fleet.plan(0, 5), 201)
    assert fleet.all_exposures() == rows
    assert fleet.summary() == summary
    assert fleet.deployment("d1")["packages"] == [{"package": "libz", "version": "1.0.0"}]


def test_the_plan_closes_the_exposure_after_the_next_scan(fleet):
    fleet.exposed()
    plan = ok(fleet.plan(0, 1), 201).json()["plan"]
    assert len(plan["upgrades"]) == 1
    u = plan["upgrades"][0]
    ok(fleet.scan("d1", 1, {u["package"]: u["version"]}), 200)
    assert fleet.all_exposures() == []


# --- rule 3 ---------------------------------------------------------------------------------

def test_only_deployments_in_their_windows_are_upgraded(fleet):
    """d1 windows [0,3], d2 [1,4], d3 every day; all three run libz 1.0.0 and are exposed."""
    fleet.libz()
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    for d in ("d1", "d2", "d3"):
        ok(fleet.scan(d, 0, {"libz": "1.0.0"}), 200)
    expect = {0: {"d1", "d3"}, 1: {"d2", "d3"}, 2: {"d3"}, 3: {"d1", "d3"}, 4: {"d2", "d3"},
              5: {"d3"}, 6: {"d3"}, 7: {"d1", "d3"}, 8: {"d2", "d3"}}
    for day, who in expect.items():
        plan = ok(fleet.plan(day, 10), 201).json()["plan"]
        assert {u["deployment_id"] for u in plan["upgrades"]} == who, (day, plan)


def test_only_packages_the_deployment_runs_and_only_released_newer_versions(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.release("libq", "1.5.0", 0), 201)
    # fixed in versions that are not released yet: nothing can close these
    ok(fleet.advisory("A1", ranges=[{"introduced": None, "fixed": "1.3.0"}]), 201)
    ok(fleet.advisory("A2", package="libq", ranges=[{"introduced": None, "fixed": "2.0.0"}]), 201)
    ok(fleet.scan("d3", 0, {"libz": "1.2.0", "libq": "1.5.0"}), 200)
    assert ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"] == []


def test_a_fix_released_later_becomes_plannable(fleet):
    fleet.libz()
    ok(fleet.advisory("A2", ranges=[{"introduced": "1.0.0", "fixed": "1.3.0"}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    assert ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"] == []
    ok(fleet.release("libz", "1.3.0", 1), 201)
    plan = ok(fleet.plan(7, 9), 201).json()["plan"]       # day 7 is in d1's windows again
    assert plan["upgrades"] == [{"deployment_id": "d1", "package": "libz", "version": "1.3.0"}]


def test_never_a_downgrade_or_the_same_version(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0", "2.0.0", "3.0.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.1.0", "fixed": "2.0.0"}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.2.0"}), 200)
    for u in ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"]:
        assert vkey(u["version"]) > vkey("1.2.0") and not inside(u["version"], [
            {"introduced": "1.1.0", "fixed": "2.0.0"}])


def test_an_exposure_cannot_be_closed_by_an_older_release(fleet):
    for v in ("0.5.0", "1.0.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": None}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    assert ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"] == []


def test_at_most_one_upgrade_per_deployment_and_package(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", severity=80, ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    ok(fleet.advisory("A2", severity=70, ranges=[{"introduced": "1.1.0", "fixed": "1.2.0"}]), 201)
    ok(fleet.advisory("A3", severity=60, ranges=[{"introduced": "1.0.0", "fixed": "1.3.0"}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    ok(fleet.scan("d3", 0, {"libz": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"]
    pairs = [(u["deployment_id"], u["package"]) for u in plan]
    assert len(pairs) == len(set(pairs))
    assert {d for d, _ in pairs} == {"d1", "d3"}


def test_a_deployment_with_two_packages_can_get_two_upgrades(fleet):
    for p in ("libz", "libq"):
        for v in ("1.0.0", "1.1.0"):
            ok(fleet.release(p, v, 0), 201)
        ok(fleet.advisory(f"A-{p}", package=p, ranges=[{"introduced": None, "fixed": "1.1.0"}]),
           201)
    ok(fleet.scan("d3", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 9), 201).json()["plan"]["upgrades"]
    assert sorted((u["package"], u["version"]) for u in plan) == [("libq", "1.1.0"),
                                                                  ("libz", "1.1.0")]
    assert {u["deployment_id"] for u in plan} == {"d3"}


def test_never_more_than_slots_upgrades(fleet):
    fleet.libz()
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    for d in ("d1", "d2", "d3"):
        ok(fleet.scan(d, 0, {"libz": "1.0.0"}), 200)
    for day, slots in ((0, 0), (7, 1)):
        plan = ok(fleet.plan(day, slots), 201).json()["plan"]
        assert len(plan["upgrades"]) == slots


# --- rule 4 ---------------------------------------------------------------------------------

@pytest.mark.parametrize("slots", [1, 2, 3, 4, 5, 9])
def test_plan_is_full_or_nothing_more_would_close(make_fleet, slots):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 1 + i % 5,
                            "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(1, 5)]
    f = make_fleet(body)
    f.libz()
    ok(f.advisory("A1", severity=50, ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    for d in body["deployments"]:
        ok(f.scan(d["deployment_id"], 0, {"libz": "1.0.0"}), 200)
    m = model_of(f)
    m.releases = {"libz": {"1.0.0", "1.1.0", "1.2.0"}}
    m.advisories["A1"] = {"advisory_id": "A1", "package": "libz", "severity": 50,
                          "ranges": [{"introduced": "1.0.0", "fixed": "1.1.0"}],
                          "exploited_day": None, "day": 0}
    plan = check_plan(f, m, 0, slots)
    assert len(plan) == min(slots, 4)


def test_slots_to_spare_still_close_everything_closable(fleet):
    fleet.libz()
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.release("libq", "1.1.0", 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    ok(fleet.advisory("A2", package="libq", ranges=[{"introduced": None, "fixed": "1.1.0"}]), 201)
    ok(fleet.scan("d3", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 1000), 201).json()["plan"]["upgrades"]
    assert {(u["deployment_id"], u["package"]) for u in plan} >= {
        ("d3", "libz"), ("d3", "libq"), ("d1", "libz")}


def test_nothing_to_close_means_an_empty_plan_whatever_the_slots(fleet):
    fleet.libz()
    ok(fleet.scan("d3", 0, {"libz": "1.0.0"}), 200)           # running software, no advisory
    assert ok(fleet.plan(0, 50), 201).json()["plan"]["upgrades"] == []


def test_an_exposure_outside_the_windows_does_not_make_an_empty_plan_wrong(fleet):
    fleet.exposed(deployment_id="d2")                       # d2 windows [1,4]; day 0 is closed
    assert ok(fleet.plan(0, 5), 201).json()["plan"]["upgrades"] == []
    plan = ok(fleet.plan(1, 5), 201).json()["plan"]["upgrades"]
    assert [u["deployment_id"] for u in plan] == ["d2"]


def test_an_upgrade_that_closes_nothing_is_not_required_and_one_that_closes_is(fleet):
    """d3 is exposed on libz; its libq has no advisory. Slots 1: the libz upgrade goes in."""
    fleet.libz()
    ok(fleet.release("libq", "1.0.0", 0), 201)
    ok(fleet.release("libq", "1.1.0", 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
    ok(fleet.scan("d3", 0, {"libz": "1.0.0", "libq": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 1), 201).json()["plan"]["upgrades"]
    assert len(plan) == 1 and plan[0]["package"] == "libz"


def test_a_closing_version_is_outside_every_range_of_the_advisory(fleet):
    for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0", "1.4.0"):
        ok(fleet.release("libz", v, 0), 201)
    ranges = [{"introduced": "1.0.0", "fixed": "1.2.0"}, {"introduced": "1.3.0", "fixed": "1.4.0"}]
    ok(fleet.advisory("A1", ranges=ranges), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 1), 201).json()["plan"]["upgrades"]
    assert len(plan) == 1 and plan[0]["version"] in ("1.2.0", "1.4.0")


# --- ordering when slots are short ------------------------------------------------------------

def test_heavier_exposures_go_first_when_slots_are_short(make_fleet):
    """Ten deployments patchable every day, one independent exposure each, equal likelihood
    and severities in one band: the weights differ only by criticality x severity. A plan of
    four upgrades must close the four heaviest, whatever else a planner weighs."""
    body = std_reset()
    crit = [1, 2, 3, 4, 5, 1, 2, 3, 4, 5]
    body["deployments"] = [{"deployment_id": f"d{i:02}", "team_id": "t1", "criticality": c,
                            "windows": [0, 1, 2, 3, 4, 5, 6]} for i, c in enumerate(crit)]
    f = make_fleet(body)
    severity = [41, 55, 60, 47, 66, 50, 62, 48, 58, 52]
    # one package per deployment, so each advisory hits only its own deployment
    for i, d in enumerate(body["deployments"]):
        ok(f.release(f"lib{i:02}", "1.0.0", 0), 201)
        ok(f.release(f"lib{i:02}", "1.1.0", 0), 201)
    for i, d in enumerate(body["deployments"]):
        ok(f.advisory(f"B{i:02}", package=f"lib{i:02}", severity=severity[i], likelihood=100,
                      ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
        ok(f.scan(d["deployment_id"], 0, {f"lib{i:02}": "1.0.0"}), 200)
    weights = sorted(((crit[i] * severity[i], f"d{i:02}") for i in range(10)), reverse=True)
    heaviest = {d for _, d in weights[:4]}
    plan = ok(f.plan(0, 4), 201).json()["plan"]["upgrades"]
    assert {u["deployment_id"] for u in plan} == heaviest, (weights, plan)


def test_an_exploited_exposure_outranks_a_heavier_plain_one(make_fleet):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 5 if i == 1
                            else 2, "windows": [0, 1, 2, 3, 4, 5, 6]} for i in (1, 2, 3)]
    f = make_fleet(body)
    for i in (1, 2, 3):
        ok(f.release(f"lib{i}", "1.0.0", 0), 201)
        ok(f.release(f"lib{i}", "1.1.0", 0), 201)
        ok(f.advisory(f"A{i}", package=f"lib{i}", severity=60, likelihood=100,
                      ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
        ok(f.scan(f"d{i}", 0, {f"lib{i}": "1.0.0"}), 200)
    # d1 is the heaviest by criticality (5 x 60 = 300); d2 (2 x 60 x 10 = 1200) is exploited
    ok(f.exploit("A2", 1), 200)
    plan = ok(f.plan(1, 1), 201).json()["plan"]["upgrades"]
    assert [u["deployment_id"] for u in plan] == ["d2"]


def test_criticality_change_is_used_by_the_plan_asked_after_it(make_fleet):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 3,
                            "windows": [0, 1, 2, 3, 4, 5, 6]} for i in (1, 2)]
    f = make_fleet(body)
    for i in (1, 2):
        ok(f.release(f"lib{i}", "1.0.0", 0), 201)
        ok(f.release(f"lib{i}", "1.1.0", 0), 201)
        ok(f.advisory(f"A{i}", package=f"lib{i}", severity=60, likelihood=100,
                      ranges=[{"introduced": "1.0.0", "fixed": "1.1.0"}]), 201)
        ok(f.scan(f"d{i}", 0, {f"lib{i}": "1.0.0"}), 200)
    ok(f.change("d2", 1, criticality=5), 200)
    plan = ok(f.plan(1, 1), 201).json()["plan"]["upgrades"]
    assert [u["deployment_id"] for u in plan] == ["d2"]
    ok(f.change("d1", 2, criticality=5), 200)
    ok(f.change("d2", 2, criticality=1), 200)
    plan = ok(f.plan(2, 1), 201).json()["plan"]["upgrades"]
    assert [u["deployment_id"] for u in plan] == ["d1"]
