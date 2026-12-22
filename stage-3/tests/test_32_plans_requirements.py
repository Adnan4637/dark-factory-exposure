"""Stage 3, "Plans": rule 3 gains the requirement sentence, rule 4 speaks of sets of upgrades.

Requirement groups:
  S3.plan.r3     after a deployment's upgrades in a plan are carried out together, every requirement
                 of an upgraded package holds, and so does every requirement on an upgraded package
  S3.plan.r4     a plan takes fewer than `slots` slots only when no set of one deployment's upgrades
                 that rule 3 allows to be added to the plan together would close an open exposure
  S3.plan.example  the worked example of the spec, with three slots and with two
  S3.plan.stage2   yanked releases, frozen deployments, windows and slot sharing still apply to every
                 upgrade in a set
Every plan is also checked against the model (model3) for rules 3 and 4.
"""
from __future__ import annotations

import pytest

from api import ok
from conftest import std_reset
from mirror import Mirror
from model2 import cost

ALL = (0, 1, 2, 3, 4, 5, 6)


def need(package, introduced=None, fixed=None) -> tuple:
    return (package, introduced, fixed)


def mirror_of(make_fleet, n=1, windows=ALL, criticality=1) -> Mirror:
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i}", "team_id": "t1" if i % 2 else "t2",
                            "criticality": criticality, "windows": list(windows)}
                           for i in range(1, n + 1)]
    return Mirror(make_fleet(body), body)


def example(make_fleet, n=1, eco="wren", severity=80, windows=ALL) -> Mirror:
    """The spec's example: libz, api and worker at 1.0.0; both clients require libz below 1.1.0; an
    advisory covers libz below 1.1.0; api 2.0.0 requires libz 1.1.0 or newer; worker 2.0.0 requires
    libz from 1.1.0 up to, but excluding, 2.0.0. libz 2.0.0 is released as well."""
    m = mirror_of(make_fleet, n, windows)
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        m.release(eco, "libz", v, 0)
    m.release(eco, "api", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release(eco, "api", "2.0.0", 0, [need("libz", "1.1.0", None)])
    m.release(eco, "worker", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release(eco, "worker", "2.0.0", 0, [need("libz", "1.1.0", "2.0.0")])
    m.advisory("A1", eco, "libz", [{"introduced": None, "fixed": "1.1.0"}], severity, 0)
    for i in range(1, n + 1):
        m.scan(f"d{i}", 0, {(eco, p): "1.0.0" for p in ("libz", "api", "worker")})
    return m


def shape(plan):
    return sorted((u["deployment_id"], u["package"], u["version"]) for u in plan)


FULL = [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0"), ("d1", "worker", "2.0.0")]


# --- the example of the spec ----------------------------------------------------------------

@pytest.mark.parametrize("eco", ["wren", "heron", "crane", "plain"])
@pytest.mark.parametrize("slots", [3, 4, 5, 1000])
def test_three_slots_move_both_clients_and_libz_together(make_fleet, eco, slots):
    if eco == "plain":
        m = example(make_fleet, eco="plain")
    elif eco == "wren":
        m = example(make_fleet)
    else:
        m = mirror_of(make_fleet)
        one, two, three = ("1.0", "1.1", "2.0") if eco == "heron" else ("1.0-1", "1.1-1", "2.0-1")
        for v in (one, two, three):
            m.release(eco, "libz", v, 0)
        m.release(eco, "api", one, 0, [need("libz", None, two)])
        m.release(eco, "api", three, 0, [need("libz", two, None)])
        m.release(eco, "worker", one, 0, [need("libz", None, two)])
        m.release(eco, "worker", three, 0, [need("libz", two, three)])
        m.advisory("A1", eco, "libz", [{"introduced": None, "fixed": two}], 80, 0)
        m.scan("d1", 0, {(eco, p): one for p in ("libz", "api", "worker")})
    plan = m.plan(0, slots)
    assert len(plan) == 3 and {u["package"] for u in plan} == {"libz", "api", "worker"}
    by = {u["package"]: u["version"] for u in plan}
    if eco in ("plain", "wren"):
        assert by == {"libz": "1.1.0", "api": "2.0.0", "worker": "2.0.0"}
    elif eco == "heron":
        assert by == {"libz": "1.1", "api": "2.0", "worker": "2.0"}
    else:
        assert by == {"libz": "1.1-1", "api": "2.0-1", "worker": "2.0-1"}
    assert ok(m.fleet.exposures()).json()["exposures"], "the plan is not carried out by planning"


@pytest.mark.parametrize("slots", [0, 1, 2])
def test_with_fewer_than_three_slots_no_set_fits_and_nothing_is_planned(make_fleet, slots):
    m = example(make_fleet)
    assert m.plan(0, slots) == []


def test_libz_alone_is_never_moved_because_it_would_break_the_clients(make_fleet):
    m = example(make_fleet)
    for slots in range(0, 8):
        plan = m.plan(slots, slots)            # a new day each time keeps the plans apart
        if slots >= 3:
            assert shape(plan) == FULL
        else:
            assert plan == []


def test_the_example_two_days_running_with_a_scan_in_between(make_fleet):
    m = example(make_fleet)
    assert shape(m.plan(0, 3)) == FULL
    # the deployment now runs what the plan said; the exposure is closed
    m.scan("d1", 1, {("wren", "libz"): "1.1.0", ("wren", "api"): "2.0.0",
                     ("wren", "worker"): "2.0.0"})
    assert ok(m.fleet.exposures()).json()["exposures"] == []
    assert m.plan(1, 3) == []
    assert m.plan(2, 1) == []


def test_two_slots_become_enough_when_the_worker_does_not_need_to_move(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "api", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release("wren", "api", "2.0.0", 0, [need("libz", "1.1.0", None)])
    m.release("wren", "worker", "1.0.0", 0, [])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", p): "1.0.0" for p in ("libz", "api", "worker")})
    assert m.plan(0, 1) == []
    assert shape(m.plan(1, 2)) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0")]
    assert shape(m.plan(2, 9)) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.0")]


# --- rule 3 ---------------------------------------------------------------------------------

def test_a_requirement_of_an_upgraded_package_must_hold_afterwards(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "2.0.0"):
        m.release("wren", "app", v, 0, [need("libz", "1.5.0", None)] if v == "2.0.0" else [])
    for v in ("1.0.0", "1.5.0"):
        m.release("wren", "libz", v, 0)
    m.advisory("A1", "wren", "app", [{"introduced": None, "fixed": "2.0.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    # app 2.0.0 needs libz 1.5.0, which is not what runs: the app can move only with libz
    plan = m.plan(0, 1)
    assert plan == []
    assert shape(m.plan(1, 2)) == [("d1", "app", "2.0.0"), ("d1", "libz", "1.5.0")]


def test_a_requirement_on_a_package_that_is_not_run_does_not_hold(make_fleet):
    m = mirror_of(make_fleet)
    m.release("wren", "app", "1.0.0", 0)
    m.release("wren", "app", "2.0.0", 0, [need("libz")])
    m.advisory("A1", "wren", "app", [{"introduced": None, "fixed": "2.0.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0"})
    assert m.plan(0, 5) == []                  # libz is not run, so "app 2.0.0 requires libz" fails


def test_the_requirements_of_the_version_left_behind_do_not_count(make_fleet):
    m = mirror_of(make_fleet)
    m.release("wren", "app", "1.0.0", 0, [need("libz", "1.0.0", "1.1.0")])
    m.release("wren", "app", "2.0.0", 0)
    m.release("wren", "libz", "1.0.0", 0)
    m.advisory("A1", "wren", "app", [{"introduced": None, "fixed": "2.0.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    assert shape(m.plan(0, 3)) == [("d1", "app", "2.0.0")]


def test_a_requirement_on_an_upgraded_package_must_hold_afterwards(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", None, "2.0.0")])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    plan = m.plan(0, 5)
    assert shape(plan) == [("d1", "libz", "1.1.0")]          # 2.0.0 would break app, 1.1.0 does not


def test_a_requirement_that_did_not_hold_and_does_not_after_is_still_not_allowed(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", "5.0.0", None)])      # never holds
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    assert m.plan(0, 5) == []


def test_a_requirement_that_did_not_hold_may_hold_after(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", "1.2.0", None)])     # does not hold yet
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    assert shape(m.plan(0, 5)) == [("d1", "libz", "1.2.0")]


def test_untouched_requirements_that_do_not_hold_do_not_block_other_upgrades(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "other", v, 0)
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", "5.0.0", None)])      # never holds
    m.advisory("A1", "wren", "other", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0",
                     ("wren", "other"): "1.0.0"})
    assert shape(m.plan(0, 5)) == [("d1", "other", "1.1.0")]


def test_requirements_are_per_deployment(make_fleet):
    m = mirror_of(make_fleet, 2)
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release("wren", "app", "2.0.0", 0, [need("libz", "1.1.0", None)])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    m.scan("d2", 0, {("wren", "libz"): "1.0.0"})            # no app here: libz moves on its own
    plan = m.plan(0, 5)
    assert shape(plan) == [("d1", "app", "2.0.0"), ("d1", "libz", "1.1.0"),
                           ("d2", "libz", "1.1.0")]
    assert cost(plan) == 2                                   # libz 1.1.0 shares one slot


def test_a_set_names_the_only_release_both_ends_accept(make_fleet):
    """libz 1.1.0 closes the exposure but app 1.0.0 wants it below 1.1.0 and app 2.0.0 wants it from
    1.2.0: libz 1.2.0 with app 2.0.0 is the one set."""
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "1.1.0", "1.2.0", "1.3.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release("wren", "app", "2.0.0", 0, [need("libz", "1.2.0", "1.3.0")])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    plan = m.plan(0, 2)
    assert shape(plan) == [("d1", "app", "2.0.0"), ("d1", "libz", "1.2.0")]


def test_a_chain_of_three_moves_together(make_fleet):
    m = mirror_of(make_fleet)
    for v in ("1.0.0", "2.0.0"):
        m.release("wren", "libz", v, 0)
    m.release("wren", "mid", "1.0.0", 0, [need("libz", None, "2.0.0")])
    m.release("wren", "mid", "2.0.0", 0, [need("libz", "2.0.0", None)])
    m.release("wren", "app", "1.0.0", 0, [need("mid", None, "2.0.0")])
    m.release("wren", "app", "2.0.0", 0, [need("mid", "2.0.0", None)])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "2.0.0"}], 95, 0)
    m.scan("d1", 0, {("wren", p): "1.0.0" for p in ("libz", "mid", "app")})
    assert m.plan(0, 2) == []
    assert shape(m.plan(1, 3)) == [("d1", "app", "2.0.0"), ("d1", "libz", "2.0.0"),
                                   ("d1", "mid", "2.0.0")]


def test_a_cycle_of_requirements_is_mended_together_too(make_fleet):
    m = mirror_of(make_fleet)
    m.release("wren", "a", "1.0.0", 0, [need("b", None, "2.0.0")])
    m.release("wren", "a", "2.0.0", 0, [need("b", "2.0.0", None)])
    m.release("wren", "b", "1.0.0", 0, [need("a", None, "2.0.0")])
    m.release("wren", "b", "2.0.0", 0, [need("a", "2.0.0", None)])
    m.advisory("A1", "wren", "a", [{"introduced": None, "fixed": "2.0.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "a"): "1.0.0", ("wren", "b"): "1.0.0"})
    assert m.plan(0, 1) == []
    assert shape(m.plan(1, 2)) == [("d1", "a", "2.0.0"), ("d1", "b", "2.0.0")]


# --- rule 4 ---------------------------------------------------------------------------------

def test_a_plan_that_could_still_close_something_is_not_allowed_to_stop_short(make_fleet):
    """Plenty of slots, a closable exposure on each of three deployments."""
    m = example(make_fleet, n=3)
    plan = m.plan(0, 9)
    assert len(plan) == 9 and cost(plan) == 3                 # the three sets share their slots
    assert {u["deployment_id"] for u in plan} == {"d1", "d2", "d3"}


def test_slot_sharing_lets_one_set_serve_every_deployment(make_fleet):
    m = example(make_fleet, n=4)
    plan = m.plan(0, 3)
    assert cost(plan) == 3 and len(plan) % 3 == 0 and len(plan) >= 3   # a full plan may stop here
    m = example(make_fleet, n=4)
    assert m.plan(0, 2) == []


def test_plain_upgrades_do_not_share_slots_in_a_set(make_fleet):
    m = example(make_fleet, n=2, eco="plain")
    plan = m.plan(0, 5)                    # one set of three fits, a second one would take six
    assert len(plan) == 3 and len({u["deployment_id"] for u in plan}) == 1
    m = example(make_fleet, n=2, eco="plain")
    plan = m.plan(0, 6)
    assert len(plan) == 6 and cost(plan) == 6


def test_the_set_is_chosen_by_what_the_plan_can_afford(make_fleet):
    """d1 needs a set of three, d2 only one upgrade, and four slots cannot do both sets of three."""
    m = mirror_of(make_fleet, 2, criticality=1)
    for v in ("1.0.0", "1.1.0", "2.0.0"):
        m.release("plain", "libz", v, 0)
    m.release("plain", "api", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release("plain", "api", "2.0.0", 0, [need("libz", "1.1.0", None)])
    m.release("plain", "worker", "1.0.0", 0, [need("libz", None, "1.1.0")])
    m.release("plain", "worker", "2.0.0", 0, [need("libz", "1.1.0", "2.0.0")])
    m.release("plain", "solo", "1.0.0", 0)
    m.release("plain", "solo", "1.1.0", 0)
    m.advisory("A1", "plain", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.advisory("A2", "plain", "solo", [{"introduced": None, "fixed": "1.1.0"}], 30, 0)
    m.scan("d1", 0, {("plain", p): "1.0.0" for p in ("libz", "api", "worker")})
    m.scan("d2", 0, {("plain", "solo"): "1.0.0"})
    plan = m.plan(0, 4)
    assert len(plan) == 4 and cost(plan) == 4
    assert ("d2", "solo", "1.1.0") in shape(plan) and len({u["deployment_id"] for u in plan}) == 2
    plan = m.plan(1, 3)
    # the set of three, or solo alone (the set no longer fits beside it): both follow the rules
    assert len(plan) in (1, 3)


def test_a_closable_exposure_on_a_deployment_outside_its_window_does_not_count(make_fleet):
    m = example(make_fleet, windows=(2,))
    assert m.plan(0, 9) == []                                # day 0 is not in its windows
    assert shape(m.plan(2, 9)) == FULL


# --- yanked releases, frozen deployments, slots, in sets -------------------------------------

def test_a_yanked_release_is_not_in_a_set(make_fleet):
    m = example(make_fleet)
    m.release("wren", "api", "2.1.0", 0, [need("libz", "1.1.0", None)])
    m.yank("wren", "api", "2.0.0", 0)
    plan = m.plan(0, 3)
    assert shape(plan) == [("d1", "api", "2.1.0"), ("d1", "libz", "1.1.0"),
                           ("d1", "worker", "2.0.0")]


def test_a_set_that_needs_a_yanked_release_leaves_the_exposure_open(make_fleet):
    m = example(make_fleet)
    m.yank("wren", "worker", "2.0.0", 0)
    assert m.plan(0, 9) == []
    m.yank("wren", "libz", "1.1.0", 1)
    assert m.plan(1, 9) == []


def test_a_yanked_alternative_leaves_the_other_one(make_fleet):
    m = example(make_fleet)
    m.release("wren", "libz", "1.1.5", 0)
    m.yank("wren", "libz", "1.1.0", 0)
    plan = m.plan(0, 3)
    assert shape(plan) == [("d1", "api", "2.0.0"), ("d1", "libz", "1.1.5"),
                           ("d1", "worker", "2.0.0")]


def test_a_frozen_deployment_gets_no_set_and_its_neighbour_does(make_fleet):
    m = example(make_fleet, n=2)
    m.freeze("d1", 3, 5, 0)
    plan = m.plan(2, 9)
    assert {u["deployment_id"] for u in plan} == {"d1", "d2"} and len(plan) == 6
    plan = m.plan(3, 9)
    assert {u["deployment_id"] for u in plan} == {"d2"} and len(plan) == 3
    plan = m.plan(5, 9)
    assert {u["deployment_id"] for u in plan} == {"d2"}
    plan = m.plan(6, 9)
    assert {u["deployment_id"] for u in plan} == {"d1", "d2"}


def test_slots_are_counted_after_sharing_for_a_set(make_fleet):
    m = example(make_fleet, n=2)
    m.release("wren", "libz", "1.1.5", 0)
    plan = m.plan(0, 3)                    # the sets share their slots only when they name one release
    assert cost(plan) == 3 and len(plan) % 3 == 0


# --- the shape of a plan --------------------------------------------------------------------

def test_a_set_names_ecosystem_package_and_release_as_released(make_fleet):
    m = mirror_of(make_fleet)
    m.release("heron", "libz", "1.0", 0)
    m.release("heron", "libz", "1.1.0", 0)
    m.release("heron", "app", "1", 0, [need("libz", None, "1.1")])
    m.release("heron", "app", "2.0.0.0", 0, [need("libz", "1.1", None)])
    m.advisory("A1", "heron", "libz", [{"introduced": None, "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("heron", "libz"): "1.0.0", ("heron", "app"): "1.0"})
    plan = ok(m.fleet.plan(0, 2), 201).json()["plan"]
    assert sorted((u["ecosystem"], u["package"], u["version"]) for u in plan["upgrades"]) == \
        [("heron", "app", "2.0.0.0"), ("heron", "libz", "1.1.0")]
    assert all(set(u) == {"deployment_id", "ecosystem", "package", "version"}
               for u in plan["upgrades"])


def test_a_refused_plan_request_still_refuses_the_same_way(make_fleet):
    m = example(make_fleet)
    from api import error
    error(m.fleet.plan(0, -1), 422, "validation_failed")
    error(m.fleet.plan(0, 1001), 422, "validation_failed")
    ok(m.fleet.plan(0, 1000), 201)
    error(m.fleet.plan(0, 3), 409, "already_planned")
