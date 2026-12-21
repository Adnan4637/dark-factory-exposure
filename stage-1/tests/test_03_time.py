"""Spec section 3: the service's time is the request's `day`.

Requirement groups:
  R3.days      stale_time for a day below the highest accepted day; equal is fine
  R3.rise      the highest day rises only with a 200 or 201
  R3.windows   day d is in a deployment's windows when d mod 7 is one of them
  R3.exact     integer days, exact arithmetic
"""
from __future__ import annotations

import pytest

from api import error, ok


def test_the_highest_day_starts_at_zero_and_follows_accepted_requests(fleet):
    assert fleet.summary()["day"] == 0
    ok(fleet.release("libz", "1.0.0", 5), 201)
    assert fleet.summary()["day"] == 5
    ok(fleet.release("libz", "1.0.1", 5), 201)           # equal day is accepted
    ok(fleet.release("libz", "1.0.2", 9), 201)
    assert fleet.summary()["day"] == 9


def test_a_lower_day_is_409_stale_time_and_changes_nothing(fleet):
    ok(fleet.release("libz", "1.0.0", 9), 201)
    error(fleet.release("libz", "1.0.1", 8), 409, "stale_time")
    assert fleet.summary()["day"] == 9
    # the refused release was not stored
    ok(fleet.release("libz", "1.0.1", 9), 201)


@pytest.mark.parametrize("name", ["release", "advisory", "exploit", "scan", "change", "plan",
                                  "token"])
def test_every_state_changing_request_is_stale_checked(fleet, name):
    fleet.libz()
    ok(fleet.advisory("A0", day=0), 201)
    ok(fleet.release("libz", "1.3.0", 20), 201)
    calls = {
        "release": lambda: fleet.release("libz", "1.4.0", 19),
        "advisory": lambda: fleet.advisory("A1", day=19),
        "exploit": lambda: fleet.exploit("A0", 19),
        "scan": lambda: fleet.scan("d1", 19, {"libz": "1.0.0"}),
        "change": lambda: fleet.change("d1", 19, criticality=4),
        "plan": lambda: fleet.plan(19, 3),
        "token": lambda: fleet.token("new-one", day=19, role="scanner"),
    }
    error(calls[name](), 409, "stale_time")
    assert fleet.summary()["day"] == 20
    # nothing of the refused request exists
    assert fleet.deployment("d1")["last_scan_day"] is None
    assert fleet.deployment("d1")["criticality"] == 3
    assert fleet.advisory_record("A0")["exploited_day"] is None
    ok(fleet.plan(20, 1), 201)                   # no plan was made for day 19 or 20 before
    ok(fleet.advisory("A1", day=20), 201)
    ok(fleet.token("new-one", day=20, role="scanner"), 200)
    ok(fleet.release("libz", "1.4.0", 20), 201)


def test_refusals_do_not_raise_the_highest_day(fleet):
    ok(fleet.release("libz", "1.0.0", 3), 201)
    # 409 already_released, 409 unknown_release, 404, 403, 401, 422: none moves the day
    error(fleet.release("libz", "1.0.0", 50), 409, "already_released")
    error(fleet.scan("d1", 50, {"libz": "7.7.7"}), 409, "unknown_release")
    error(fleet.exploit("none", 50), 404, "not_found")
    error(fleet.post(fleet.t1, "/plans", {"day": 50, "slots": 1}), 403, "forbidden")
    error(fleet.api.post("/plans", {"day": 50, "slots": 1}, token="nope"), 401, "unauthenticated")
    error(fleet.post(fleet.ops, "/plans", {"day": 50, "slots": -1}), 422, "validation_failed")
    error(fleet.token("t1-tok", day=50, role="feed"), 409, "token_taken")
    error(fleet.token("x", day=50, team_id="ghost"), 404, "not_found")
    assert fleet.summary()["day"] == 3
    ok(fleet.release("libz", "1.0.1", 4), 201)       # day 4 is still acceptable


def test_a_stale_refusal_does_not_lower_or_raise_the_day(fleet):
    ok(fleet.release("libz", "1.0.0", 30), 201)
    for _ in range(3):
        error(fleet.release("libz", "1.0.1", 29), 409, "stale_time")
    assert fleet.summary()["day"] == 30


def test_gets_do_not_move_the_day(fleet):
    fleet.exposed()
    ok(fleet.release("libz", "9.0.0", 12), 201)
    for _ in range(3):
        fleet.summary()
        fleet.all_exposures()
        fleet.deployment("d1")
    assert fleet.summary()["day"] == 12


def test_a_plan_for_a_later_day_raises_the_day_and_a_plan_may_skip_days(fleet):
    ok(fleet.plan(3, 1), 201)
    ok(fleet.plan(10, 1), 201)
    assert fleet.summary()["day"] == 10
    error(fleet.plan(9, 1), 409, "stale_time")


def test_overdue_follows_the_highest_day_not_a_clock(fleet):
    fleet.exposed(severity=95)               # fix_by = 0 + 7
    rows = fleet.all_exposures()
    assert rows[0]["fix_by"] == 7 and rows[0]["overdue"] is False
    ok(fleet.release("libz", "5.0.0", 7), 201)
    assert fleet.all_exposures()[0]["overdue"] is False       # day 7 is not > 7
    ok(fleet.release("libz", "5.0.1", 8), 201)
    assert fleet.all_exposures()[0]["overdue"] is True
    assert fleet.summary()["overdue"] == 1


@pytest.mark.parametrize("big", [2 ** 53 - 20, 2 ** 53 + 1, 10 ** 18])
def test_exact_integer_days(fleet, big):
    """The spec gives days no upper bound and asks for exact arithmetic: a day a double cannot
    hold must still add up exactly."""
    fleet.libz(day=big)
    ok(fleet.advisory("A1", day=big, severity=95), 201)
    ok(fleet.scan("d1", big, {"libz": "1.0.0"}), 200)
    row = fleet.all_exposures()[0]
    assert row["opened_day"] == big and row["fix_by"] == big + 7
    assert fleet.summary()["day"] == big
    error(fleet.release("libz", "9.9.9", big - 1), 409, "stale_time")
    ok(fleet.release("libz", "9.9.9", big + 8), 201)
    assert fleet.all_exposures()[0]["overdue"] is True


@pytest.mark.parametrize("day,windowed", [(0, True), (3, True), (7, True), (10, True),
                                          (700, True), (703, True), (1, False), (2, False),
                                          (4, False), (6, False), (8, False), (13, False)])
def test_windows_are_day_mod_7(fleet, day, windowed):
    """d1 has windows [0, 3]; its exposure is closable only on windowed days."""
    fleet.libz(day=0)
    ok(fleet.advisory("A1", day=0), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0"}), 200)
    plan = ok(fleet.plan(day, 5), 201).json()["plan"]
    mine = [u for u in plan["upgrades"] if u["deployment_id"] == "d1"]
    assert bool(mine) == windowed, plan


def test_a_change_of_windows_applies_from_its_day(fleet):
    fleet.exposed()
    ok(fleet.change("d1", 0, windows=[5]), 200)
    assert [u for u in ok(fleet.plan(0, 5), 201).json()["plan"]["upgrades"]
            if u["deployment_id"] == "d1"] == []
    ok(fleet.change("d1", 1, windows=[1]), 200)
    assert len([u for u in ok(fleet.plan(1, 5), 201).json()["plan"]["upgrades"]
                if u["deployment_id"] == "d1"]) == 1
