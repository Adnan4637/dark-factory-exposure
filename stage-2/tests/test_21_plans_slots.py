"""Stage 2, "Plans", "Yanked releases" and "Freezes" as they bear on a plan.

Requirement groups:
  S2.slots    upgrades of one non-plain package to one version share a slot; a plain upgrade takes
              its own; rules 3 and 4 count slots
  S2.yank     no plan upgrades to a yanked release, whichever way the version was written
  S2.freeze   no plan upgrades a deployment on a day it is frozen, from and until included
  S2.names    an upgrade names the ecosystem, the package and the release as released

Every plan is also checked against rules 3 and 4 of stage 1 §1 with slots counted (model2).
"""
from __future__ import annotations

import pytest

from api import ok
from conftest import std_reset
from mirror import Mirror
from model2 import cost

NON_PLAIN = ("wren", "heron", "crane")
V = {   # an old release, one inside the range, the first outside it, and a later one
    "plain": ("1.0.0", "1.5.0", "2.0.0", "2.1.0", "3.0.0"),
    "wren": ("1.0.0", "1.5.0", "2.0.0", "2.1.0", "3.0.0"),
    "heron": ("1.0", "1.5", "2.0", "2.1", "3.0"),
    "crane": ("1.0-1", "1.5-1", "2.0-1", "2.1-1", "3.0-1"),
}


def mirror_of(make_fleet, n: int, criticality=1, windows=(0, 1, 2, 3, 4, 5, 6)) -> Mirror:
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i}", "team_id": "t1" if i % 2 else "t2",
                            "criticality": criticality if isinstance(criticality, int)
                            else criticality[i - 1], "windows": list(windows)}
                           for i in range(1, n + 1)]
    return Mirror(make_fleet(body), body)


def released(m: Mirror, eco: str, package: str, day=0):
    for v in V[eco]:
        m.release(eco, package, v, day)


def upgrade_of(plan, deployment_id):
    found = [u for u in plan if u["deployment_id"] == deployment_id]
    assert len(found) <= 1, found
    return found[0] if found else None


# --- slots ----------------------------------------------------------------------------------

def spec_example(make_fleet):
    """heron libz 1.0 on d1-d3 and 1.5 on d4 (both advisories reach up to 2.1), crane libz on d5,
    and three plain exposures on d6-d8."""
    m = mirror_of(make_fleet, 8)
    for eco in ("heron", "crane", "plain"):
        released(m, eco, "libz")
    m.advisory("H1", "heron", "libz", [{"introduced": V["heron"][0], "fixed": V["heron"][2]}], 80)
    m.advisory("H2", "heron", "libz", [{"introduced": V["heron"][0], "fixed": V["heron"][3]}], 60)
    m.advisory("C1", "crane", "libz", [{"introduced": V["crane"][0], "fixed": V["crane"][2]}], 70)
    m.advisory("P1", "plain", "libz", [{"introduced": V["plain"][0], "fixed": V["plain"][2]}], 90)
    for d in ("d1", "d2", "d3"):
        m.scan(d, 0, {("heron", "libz"): V["heron"][0]})
    m.scan("d4", 0, {("heron", "libz"): V["heron"][1]})
    m.scan("d5", 0, {("crane", "libz"): V["crane"][0]})
    for d in ("d6", "d7", "d8"):
        m.scan(d, 0, {("plain", "libz"): V["plain"][0]})
    return m


@pytest.mark.parametrize("slots", [0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 1000])
def test_plans_count_slots_as_the_spec_example_says(make_fleet, slots):
    m = spec_example(make_fleet)
    plan = m.plan(0, slots)
    assert all(set(u) == {"deployment_id", "ecosystem", "package", "version"} for u in plan)
    taken = cost(plan)
    assert taken <= slots
    assert len({u["deployment_id"] for u in plan}) == len(plan)
    if slots == 0:
        assert plan == []
    if slots >= 8:
        # eight deployments run something an upgrade closes, and the slots reach them all
        assert {u["deployment_id"] for u in plan} == {f"d{i}" for i in range(1, 9)}
    # the three plain exposures never share a slot
    plain = [u for u in plan if u["ecosystem"] == "plain"]
    assert cost(plain) == len(plain)
    # what the plan names is a release as it was released
    for u in plan:
        assert u["version"] in V[u["ecosystem"]]


@pytest.mark.parametrize("eco", NON_PLAIN)
def test_one_slot_can_carry_many_deployments(make_fleet, eco):
    """Five deployments run the same old release; plain ones would need five slots."""
    m = mirror_of(make_fleet, 6)
    released(m, eco, "libz")
    released(m, "plain", "other")
    m.advisory("A1", eco, "libz", [{"introduced": V[eco][0], "fixed": V[eco][2]}], 80)
    m.advisory("P1", "plain", "other", [{"introduced": V["plain"][0], "fixed": V["plain"][2]}], 80)
    for i in range(1, 6):
        m.scan(f"d{i}", 0, {(eco, "libz"): V[eco][0]})
    m.scan("d6", 0, {("plain", "other"): V["plain"][0]})
    plan = m.plan(0, 2)
    assert cost(plan) == 2                  # more can still be closed, so both slots are used


def test_plain_upgrades_each_take_a_slot(make_fleet):
    m = mirror_of(make_fleet, 5)
    released(m, "plain", "libz")
    m.advisory("A1", "plain", "libz", [{"introduced": V["plain"][0], "fixed": V["plain"][2]}], 80)
    for i in range(1, 6):
        m.scan(f"d{i}", 0, {("plain", "libz"): V["plain"][0]})
    for day, slots, want in ((0, 3, 3), (1, 5, 5), (2, 9, 5), (3, 1, 1), (4, 0, 0)):
        assert len(m.plan(day, slots)) == want


def test_a_wren_upgrade_does_not_share_a_slot_with_a_plain_one_of_the_same_name_and_version(
        make_fleet):
    """`wren libz 2.0.0` and `plain libz 2.0.0` are two packages."""
    m = mirror_of(make_fleet, 2)
    for eco in ("wren", "plain"):
        released(m, eco, "libz")
        m.advisory(f"A-{eco}", eco, "libz",
                   [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0"})
    m.scan("d2", 0, {("plain", "libz"): "1.0.0"})
    plan = m.plan(0, 2)
    assert {(u["deployment_id"], u["ecosystem"]) for u in plan} == {("d1", "wren"),
                                                                    ("d2", "plain")}
    assert cost(plan) == 2


def test_the_same_version_in_two_ecosystems_takes_two_slots(make_fleet):
    m = mirror_of(make_fleet, 4)
    for eco in ("wren", "crane"):
        released(m, eco, "libz")
        m.advisory(f"A-{eco}", eco, "libz",
                   [{"introduced": V[eco][0], "fixed": V[eco][2]}], 80)
    m.scan("d1", 0, {("wren", "libz"): V["wren"][0]})
    m.scan("d2", 0, {("wren", "libz"): V["wren"][0]})
    m.scan("d3", 0, {("crane", "libz"): V["crane"][0]})
    m.scan("d4", 0, {("crane", "libz"): V["crane"][0]})
    plan = m.plan(0, 2)
    assert cost(plan) == 2


def test_two_packages_of_one_ecosystem_take_two_slots(make_fleet):
    m = mirror_of(make_fleet, 3)
    for package in ("liba", "libb"):
        released(m, "heron", package)
        m.advisory(f"A-{package}", "heron", package,
                   [{"introduced": "1.0", "fixed": "2.0"}], 80)
    m.scan("d1", 0, {("heron", "liba"): "1.0"})
    m.scan("d2", 0, {("heron", "liba"): "1.0"})
    m.scan("d3", 0, {("heron", "libb"): "1.0"})
    plan = m.plan(0, 2)
    assert cost(plan) == 2


def test_one_deployment_with_two_packages_can_use_two_upgrades(make_fleet):
    m = mirror_of(make_fleet, 1)
    for package in ("liba", "libb"):
        released(m, "wren", package)
        m.advisory(f"A-{package}", "wren", package,
                   [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("wren", "liba"): "1.0.0", ("wren", "libb"): "1.0.0"})
    plan = m.plan(0, 5)
    assert sorted(u["package"] for u in plan) == ["liba", "libb"]
    assert {u["deployment_id"] for u in plan} == {"d1"}


@pytest.mark.parametrize("eco", NON_PLAIN)
def test_the_slot_is_for_one_version_so_two_versions_cost_two(make_fleet, eco):
    """d1's only closer is the 2.1 release (2.0 sits in its advisory's range); d2's is 2.0."""
    m = mirror_of(make_fleet, 2)
    released(m, eco, "libz")
    m.advisory("A1", eco, "libz", [{"introduced": V[eco][0], "fixed": V[eco][1]}], 80)
    m.advisory("A2", eco, "libz", [{"introduced": V[eco][1], "fixed": V[eco][3]}], 80)
    m.scan("d1", 0, {(eco, "libz"): V[eco][1]})            # only 2.1 closes A2
    m.scan("d2", 0, {(eco, "libz"): V[eco][0]})
    plan = m.plan(0, 1)
    assert cost(plan) <= 1
    plan = m.plan(1, 2)
    assert upgrade_of(plan, "d1") is not None and upgrade_of(plan, "d2") is not None
    assert upgrade_of(plan, "d1")["version"] in (V[eco][3], V[eco][4])


# --- yanked releases ------------------------------------------------------------------------

@pytest.mark.parametrize("eco", ("plain", "wren", "heron", "crane"))
def test_no_plan_upgrades_to_a_yanked_release(make_fleet, eco):
    m = mirror_of(make_fleet, 1)
    released(m, eco, "libz")
    m.advisory("A1", eco, "libz", [{"introduced": V[eco][0], "fixed": V[eco][2]}], 80)
    m.scan("d1", 0, {(eco, "libz"): V[eco][0]})
    m.yank(eco, "libz", V[eco][2], 0)
    plan = m.plan(0, 3)
    assert plan, "a closing release is left, so rule 4 wants an upgrade"
    assert plan[0]["version"] != V[eco][2]


def test_yanking_the_only_closing_releases_leaves_no_closing_upgrade(make_fleet):
    m = mirror_of(make_fleet, 1)
    released(m, "plain", "libz")
    m.advisory("A1", "plain", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("plain", "libz"): "1.0.0"})
    for version in ("2.0.0", "2.1.0", "3.0.0"):
        m.yank("plain", "libz", version, 0)
    plan = m.plan(0, 3)
    assert all(u["version"] == "1.5.0" for u in plan)


def test_a_yank_in_another_spelling_still_blocks_the_release(make_fleet):
    m = mirror_of(make_fleet, 1)
    released(m, "heron", "libz")
    m.advisory("A1", "heron", "libz", [{"introduced": "1.0", "fixed": "2.0"}], 80)
    m.scan("d1", 0, {("heron", "libz"): "1.0"})
    m.yank("heron", "libz", "2.0.0.0", 0)               # the release is "2.0"
    plan = m.plan(0, 3)
    assert len(plan) == 1 and plan[0]["version"] != "2.0"


def test_a_yank_only_touches_its_own_ecosystem(make_fleet):
    m = mirror_of(make_fleet, 2)
    for eco in ("wren", "plain"):
        released(m, eco, "libz")
        m.advisory(f"A-{eco}", eco, "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0"})
    m.scan("d2", 0, {("plain", "libz"): "1.0.0"})
    m.yank("wren", "libz", "2.0.0", 0)
    plan = m.plan(0, 2)
    assert {u["deployment_id"] for u in plan} == {"d1", "d2"}
    assert upgrade_of(plan, "d1")["version"] != "2.0.0"


def test_a_yanked_release_may_still_be_scanned_and_still_counts_as_running(make_fleet):
    m = mirror_of(make_fleet, 1)
    released(m, "wren", "libz")
    m.advisory("A1", "wren", "libz", [{"introduced": "2.0.0", "fixed": "2.1.0"}], 80)
    m.yank("wren", "libz", "2.0.0", 0)
    m.scan("d1", 0, {("wren", "libz"): "2.0.0"})
    rows = m.fleet.all_exposures()
    assert [(r["deployment_id"], r["version"]) for r in rows] == [("d1", "2.0.0")]
    plan = m.plan(0, 2)
    assert len(plan) == 1 and plan[0]["version"] != "2.0.0"


def test_a_release_after_a_yank_is_not_affected(make_fleet):
    m = mirror_of(make_fleet, 1)
    for v in ("1.0.0", "2.0.0"):
        m.release("wren", "libz", v)
    m.advisory("A1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0"})
    m.yank("wren", "libz", "2.0.0", 0)
    m.release("wren", "libz", "2.0.1", 1)
    plan = m.plan(1, 2)
    assert [u["version"] for u in plan] == ["2.0.1"]


# --- freezes --------------------------------------------------------------------------------

def frozen_world(make_fleet, n=2):
    m = mirror_of(make_fleet, n)
    released(m, "wren", "libz")
    m.advisory("A1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    for i in range(1, n + 1):
        m.scan(f"d{i}", 0, {("wren", "libz"): "1.0.0"})
    return m


def test_a_frozen_deployment_has_no_upgrade_from_the_first_to_the_last_day(make_fleet):
    m = frozen_world(make_fleet)
    m.freeze("d1", 2, 4, 0)
    seen = {}
    for day in range(0, 8):
        plan = m.plan(day, 5)
        seen[day] = upgrade_of(plan, "d1") is not None
        assert upgrade_of(plan, "d2") is not None            # the other one is never held back
    assert seen == {0: True, 1: True, 2: False, 3: False, 4: False, 5: True, 6: True, 7: True}


def test_a_one_day_freeze_and_a_second_freeze(make_fleet):
    m = frozen_world(make_fleet, 1)
    m.freeze("d1", 1, 1, 0)
    m.freeze("d1", 3, 4, 0)
    m.freeze("d1", 6, 9, 0)
    got = [upgrade_of(m.plan(day, 3), "d1") is not None for day in range(0, 11)]
    assert got == [True, False, True, False, False, True, False, False, False, False, True]


def test_freezing_on_the_day_of_the_plan_holds_that_plan_back(make_fleet):
    m = frozen_world(make_fleet, 1)
    m.freeze("d1", 5, 5, 5)                 # told on day 5, frozen on day 5
    assert m.plan(5, 3) == []
    m.freeze("d1", 7, 7, 6)
    assert m.plan(6, 3) != []
    assert m.plan(7, 3) == []


def test_a_freeze_is_the_deployments_own(make_fleet):
    m = frozen_world(make_fleet, 3)
    m.freeze("d2", 0, 100, 0)
    plan = m.plan(0, 9)
    assert {u["deployment_id"] for u in plan} == {"d1", "d3"}


def test_a_team_can_freeze_its_own_deployment_and_it_holds(make_fleet):
    m = frozen_world(make_fleet, 2)
    token = m.fleet.t1                      # d1 is t1's (odd numbers), d2 is t2's
    m.freeze("d1", 0, 3, 0, token=token)
    plan = m.plan(0, 5)
    assert {u["deployment_id"] for u in plan} == {"d2"}


def test_a_freeze_does_not_hide_the_exposure(make_fleet):
    m = frozen_world(make_fleet, 1)
    m.freeze("d1", 0, 30, 0)
    assert [(r["deployment_id"], r["advisory_id"]) for r in m.fleet.all_exposures()] == [
        ("d1", "A1")]
    assert m.fleet.summary()["open_exposures"] == 1


def test_a_freeze_and_a_window_both_apply(make_fleet):
    m = mirror_of(make_fleet, 1, windows=(0, 3))
    released(m, "wren", "libz")
    m.advisory("A1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0"})
    m.freeze("d1", 3, 3, 0)
    days = {day: upgrade_of(m.plan(day, 3), "d1") is not None for day in range(0, 11)}
    assert [d for d, got in days.items() if got] == [0, 7, 10]


def test_a_freeze_ends_after_its_last_day_even_with_the_plans_in_between(make_fleet):
    m = frozen_world(make_fleet, 1)
    m.freeze("d1", 3, 3, 0)
    assert upgrade_of(m.plan(10, 2), "d1") is not None


def test_freezes_and_yanks_together(make_fleet):
    m = frozen_world(make_fleet, 2)
    m.yank("wren", "libz", "2.0.0", 0)
    m.freeze("d2", 0, 0, 0)
    plan = m.plan(0, 5)
    assert [u["deployment_id"] for u in plan] == ["d1"]
    assert plan[0]["version"] != "2.0.0"


def test_a_plan_asked_after_a_restart_still_respects_yanks_and_freezes(make_fleet, restart):
    m = frozen_world(make_fleet, 2)
    m.yank("wren", "libz", "2.0.0", 0)
    m.freeze("d1", 0, 0, 0)
    restart()
    plan = m.plan(0, 5)
    assert [u["deployment_id"] for u in plan] == ["d2"]
    assert plan[0]["version"] != "2.0.0"
    ok(m.fleet.plan(1, 0), 201)
