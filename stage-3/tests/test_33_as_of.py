"""Stage 3, "Reading the past": `as_of` on GET /exposures, /summary and /deployments/{id}.

Requirement groups:
  S3.asof.arg     an integer from 0 to the highest accepted day; anything else is 422
  S3.asof.fleet   the fleet at the end of that day, after every request with `day` at most as_of
  S3.asof.expo    exposures as then: version, via, exploited (exploited_day <= as_of), overdue
                  (as_of > fix_by); the other query parameters apply as without `as_of`
  S3.asof.summary `day` is as_of; counts and risk with the weights of that day
  S3.asof.depl    criticality and windows as then, the latest scan up to then, `last_scan_day`
  S3.asof.stable  the past does not change when later requests arrive, nor after a kill
"""
from __future__ import annotations

import pytest

from api import error, ok
from conftest import std_reset
from mirror import Mirror, compare, compare_past

DAYS = 41                       # days 0..40 are accepted in the history below


def need(package, introduced=None, fixed=None) -> tuple:
    return (package, introduced, fixed)


def history(make_fleet) -> Mirror:
    """Three deployments, two advisories, scans, a change of criticality and of windows, an
    exploit, a reopened exposure, a plan, and a quiet stretch up to day 40."""
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    for v in ("1.0.0", "1.0.5", "1.1.0", "1.2.0"):
        m.release("wren", "libz", v, 0)
    m.advisory("A1", "wren", "libz", [{"introduced": "1.0.0", "fixed": "1.1.0"}], 80, 0)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0"})
    m.scan("d2", 0, {("wren", "libz"): "1.0.0"})
    m.scan("d1", 2, {("wren", "libz"): "1.0.5"})
    m.exploit("A1", 3)
    ok(f.change("d2", 4, criticality=2), 200)
    m.model.change("d2", 4, criticality=2)
    m.scan("d1", 5, {("wren", "libz"): "1.1.0"})
    m.advisory("A2", "wren", "libz", [{"introduced": "1.1.0", "fixed": "1.2.0"}], 95, 6)
    ok(f.change("d1", 8, windows=[5]), 200)
    m.model.change("d1", 8, windows=[5])
    m.scan("d1", 8, {("wren", "libz"): "1.2.0"})
    m.scan("d3", 10, {("wren", "libz"): "1.0.0"})
    ok(f.change("d1", 10, criticality=5), 200)
    m.model.change("d1", 10, criticality=5)
    m.scan("d1", 12, {("wren", "libz"): "1.1.0"})
    m.plan(20, 2)
    m.release("wren", "libz", "1.3.0", 31)
    m.release("wren", "libz", "1.4.0", 40)
    return m


def rows_at(f, day, **params):
    return f.all_exposures(as_of=day, **params)


# --- the argument ----------------------------------------------------------------------------

def test_the_argument_is_an_integer_from_zero_to_the_highest_accepted_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    for day in (0, 1, 7, 39, 40):
        ok(f.exposures(as_of=day))
        ok(f.get(f.ops, "/summary", as_of=day))
        ok(f.get(f.ops, "/deployments/d1", as_of=day))
    for bad in (41, 42, 100, 10**9, -1, -40, "", "x", "1.5", "1e1", "1.0", "0x5", "4 ", " 4",
                "NaN", "null", "true", "--1", "+-1", "4,5", "4;5"):
        error(f.exposures(as_of=bad), 422, "validation_failed")
        error(f.get(f.ops, "/summary", as_of=bad), 422, "validation_failed")
        error(f.get(f.ops, "/deployments/d1", as_of=bad), 422, "validation_failed")


def test_the_argument_grows_with_the_highest_accepted_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    error(f.exposures(as_of=41), 422, "validation_failed")
    m.release("wren", "libz", "1.5.0", 41)
    ok(f.exposures(as_of=41))
    error(f.exposures(as_of=42), 422, "validation_failed")
    m.plan(45, 1)                                            # a plan moves time too
    ok(f.get(f.ops, "/summary", as_of=45))
    error(f.get(f.ops, "/summary", as_of=46), 422, "validation_failed")


def test_a_refused_request_does_not_raise_the_highest_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    error(f.release("libz", "1.0.0", 90, "wren"), 409, "already_released")
    error(f.release("libz", "bad", 90, "wren"), 422, "validation_failed")
    error(f.scan("d1", 90, {"nosuch": "1.0.0"}), 409, "unknown_release")
    error(f.plan(90, 1001), 422, "validation_failed")
    error(f.exposures(as_of=90), 422, "validation_failed")
    error(f.exposures(as_of=41), 422, "validation_failed")
    ok(f.exposures(as_of=40))


def test_on_a_fresh_service_only_day_zero_can_be_read(fleet):
    ok(fleet.exposures(as_of=0))
    assert ok(fleet.get(fleet.ops, "/summary", as_of=0)).json()["day"] == 0
    error(fleet.exposures(as_of=1), 422, "validation_failed")
    error(fleet.get(fleet.ops, "/summary", as_of=1), 422, "validation_failed")
    error(fleet.get(fleet.ops, "/deployments/d1", as_of=1), 422, "validation_failed")


def test_the_argument_is_checked_with_limit_and_after_before_anything_is_listed(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    error(f.exposures(as_of=99, limit=1), 422, "validation_failed")
    error(f.exposures(as_of=2, limit=0), 422, "validation_failed")
    error(f.exposures(as_of=2, after="d1"), 422, "validation_failed")
    error(f.exposures(as_of=2, ecosystem="nope"), 422, "validation_failed")
    ok(f.exposures(as_of=2, limit=1, after="d1/A0"))


def test_a_deployment_that_is_not_the_callers_is_404_whatever_the_argument(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    error(f.get(f.t1, "/deployments/d2", as_of=3), 404, "not_found")
    error(f.get(f.t1, "/deployments/d2", as_of=99), 404, "not_found")
    error(f.get(f.t1, "/deployments/nosuch", as_of=3), 404, "not_found")
    error(f.get(f.ops, "/deployments/nosuch", as_of=3), 404, "not_found")
    error(f.get("bad-token", "/deployments/d1", as_of=3), 401, "unauthenticated")
    error(f.get(None, "/exposures", as_of=3), 401, "unauthenticated")
    ok(f.get(f.t1, "/deployments/d1", as_of=3))
    ok(f.get(f.t2, "/deployments/d2", as_of=3))


# --- exposures as then -----------------------------------------------------------------------

def key_rows(rows):
    return [(r["deployment_id"], r["advisory_id"], r["version"], r["opened_day"], r["exploited"],
             r["overdue"], r["fix_by"]) for r in rows]


def test_exposures_as_they_stood_each_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    assert key_rows(rows_at(f, 0)) == [("d1", "A1", "1.0.0", 0, False, False, 30),
                                       ("d2", "A1", "1.0.0", 0, False, False, 30)]
    assert key_rows(rows_at(f, 1)) == key_rows(rows_at(f, 0))
    assert key_rows(rows_at(f, 2)) == [("d1", "A1", "1.0.5", 0, False, False, 30),
                                       ("d2", "A1", "1.0.0", 0, False, False, 30)]
    assert key_rows(rows_at(f, 3)) == [("d1", "A1", "1.0.5", 0, True, False, 30),
                                       ("d2", "A1", "1.0.0", 0, True, False, 30)]
    assert key_rows(rows_at(f, 4)) == key_rows(rows_at(f, 3))
    assert key_rows(rows_at(f, 5)) == [("d2", "A1", "1.0.0", 0, True, False, 30)]
    assert key_rows(rows_at(f, 6)) == [("d1", "A2", "1.1.0", 6, False, False, 13),
                                       ("d2", "A1", "1.0.0", 0, True, False, 30)]
    assert key_rows(rows_at(f, 7)) == key_rows(rows_at(f, 6))
    for day in (8, 9):
        assert key_rows(rows_at(f, day)) == [("d2", "A1", "1.0.0", 0, True, False, 30)]
    assert key_rows(rows_at(f, 11)) == key_rows(rows_at(f, 10))
    assert key_rows(rows_at(f, 10)) == [("d2", "A1", "1.0.0", 0, True, False, 30),
                                        ("d3", "A1", "1.0.0", 10, True, False, 40)]
    assert key_rows(rows_at(f, 12)) == [("d1", "A2", "1.1.0", 12, False, False, 19),
                                        ("d2", "A1", "1.0.0", 0, True, False, 30),
                                        ("d3", "A1", "1.0.0", 10, True, False, 40)]
    assert key_rows(rows_at(f, 19)) == key_rows(rows_at(f, 12))


def test_overdue_is_decided_by_the_day_read(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    d2 = lambda day: next(r for r in rows_at(f, day) if r["deployment_id"] == "d2")   # noqa: E731
    assert d2(30)["overdue"] is False and d2(31)["overdue"] is True
    assert d2(40)["overdue"] is True and d2(29)["overdue"] is False
    d1 = lambda day: next((r for r in rows_at(f, day) if r["deployment_id"] == "d1"), None)  # noqa
    assert d1(19)["overdue"] is False and d1(20)["overdue"] is True
    assert d1(40)["overdue"] is True
    assert ok(f.exposures()).json()["exposures"] == ok(f.exposures(as_of=40)).json()["exposures"]


def test_exploited_is_decided_by_the_day_read(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    assert [r["exploited"] for r in rows_at(f, 2)] == [False, False]
    assert [r["exploited"] for r in rows_at(f, 3)] == [True, True]
    # an exposure opened after the exploit is exploited from the start
    assert [r["exploited"] for r in rows_at(f, 10) if r["deployment_id"] == "d3"] == [True]
    assert [r["exploited"] for r in rows_at(f, 6) if r["advisory_id"] == "A2"] == [False]


def test_a_reopened_exposure_is_a_new_one_when_read_as_then(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    a2 = lambda day: [r for r in rows_at(f, day) if r["advisory_id"] == "A2"]   # noqa: E731
    assert [r["opened_day"] for r in a2(7)] == [6]
    assert a2(8) == [] and a2(11) == []
    assert [r["opened_day"] for r in a2(12)] == [12]
    assert [r["fix_by"] for r in a2(12)] == [19]


def test_the_version_is_the_one_it_had_then(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    d1 = lambda day: [r["version"] for r in rows_at(f, day) if r["deployment_id"] == "d1"]  # noqa
    assert d1(0) == d1(1) == ["1.0.0"]
    assert d1(2) == d1(3) == d1(4) == ["1.0.5"]
    assert d1(5) == []
    assert d1(6) == d1(7) == ["1.1.0"]


def test_via_is_the_one_it_had_then(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    m.release("wren", "libz", "1.0.0", 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "app", "2.0.0", 0, [])
    m.release("wren", "tool", "1.0.0", 0, [need("libz")])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0"})
    m.scan("d1", 3, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0", ("wren", "tool"): "1.0.0"})
    m.scan("d1", 6, {("wren", "libz"): "1.0.0", ("wren", "app"): "2.0.0", ("wren", "tool"): "1.0.0"})
    m.scan("d1", 9, {("wren", "libz"): "1.0.0", ("wren", "app"): "2.0.0"})
    via = lambda day: rows_at(f, day)[0]["via"]   # noqa: E731
    assert [via(d) for d in (0, 2, 3, 5, 6, 8, 9)] == \
        [["app"], ["app"], ["app", "tool"], ["app", "tool"], ["tool"], ["tool"], ["libz"]]
    assert ok(f.exposures()).json()["exposures"][0]["via"] == ["libz"]
    compare_past(f, m.model, range(0, 10))


def test_the_other_query_parameters_apply_as_without_as_of(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    for day in (3, 10, 12, 40):
        full = rows_at(f, day)
        assert [r["deployment_id"] for r in rows_at(f, day, deployment_id="d2")] == \
            [r["deployment_id"] for r in full if r["deployment_id"] == "d2"]
        assert rows_at(f, day, ecosystem="crane") == []
        assert rows_at(f, day, ecosystem="wren") == full
        paged = f.all_exposures(as_of=day, limit=1)
        assert paged == full
        page = ok(f.exposures(as_of=day, limit=1)).json()
        assert page["has_more"] is (len(full) > 1)
        if len(full) > 1:
            first = page["exposures"][0]
            after = f"{first['deployment_id']}/{first['advisory_id']}"
            rest = ok(f.exposures(as_of=day, after=after)).json()
            assert rest["exposures"] == full[1:] and rest["has_more"] is False
    assert [r["deployment_id"] for r in ok(f.exposures(f.t1, as_of=12)).json()["exposures"]] == \
        ["d1", "d3"]
    assert [r["deployment_id"] for r in ok(f.exposures(f.t2, as_of=12)).json()["exposures"]] == \
        ["d2"]
    assert ok(f.exposures(f.t1, as_of=3, deployment_id="d1")).json()["exposures"] == \
        [r for r in rows_at(f, 3) if r["deployment_id"] == "d1"]
    error(f.exposures(f.t1, as_of=3, deployment_id="d2"), 404, "not_found")


def test_an_after_that_is_not_an_exposure_of_that_day_still_orders(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    got = ok(f.exposures(as_of=12, after="d1/ZZ")).json()["exposures"]
    assert [(r["deployment_id"], r["advisory_id"]) for r in got] == [("d2", "A1"), ("d3", "A1")]
    got = ok(f.exposures(as_of=12, after="d2/A1")).json()["exposures"]
    assert [(r["deployment_id"], r["advisory_id"]) for r in got] == [("d3", "A1")]


# --- the summary -----------------------------------------------------------------------------

def test_the_summary_as_it_stood_each_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet

    def at(day):
        s = ok(f.get(f.ops, "/summary", as_of=day)).json()
        return (s["day"], s["open_exposures"], s["overdue"], s["exploited_open"], s["risk"])

    assert at(0) == (0, 2, 0, 0, 3 * 80 + 5 * 80)
    assert at(2) == (2, 2, 0, 0, 640)
    assert at(3) == (3, 2, 0, 2, 6400)
    assert at(4) == (4, 2, 0, 2, 3 * 800 + 2 * 800)             # d2's criticality is 2 from day 4
    assert at(5) == (5, 1, 0, 1, 2 * 800)
    assert at(6) == (6, 2, 0, 1, 2 * 800 + 3 * 95)              # A2 on d1, criticality 3
    assert at(10) == (10, 2, 0, 2, 2 * 800 + 1 * 800)           # d3 opens A1: exploited already
    assert at(12) == (12, 3, 0, 2, 2 * 800 + 800 + 5 * 95)      # d1 criticality 5 since day 10
    assert at(20) == (20, 3, 1, 2, 2 * 800 + 800 + 5 * 95 * 5)  # A2 on d1 is overdue after day 19
    assert at(31) == (31, 3, 2, 2, 2 * 800 * 5 + 800 + 5 * 95 * 5)
    assert at(40) == (40, 3, 2, 2, 2 * 800 * 5 + 800 + 5 * 95 * 5)    # d3's is due on day 40
    assert ok(f.get(f.ops, "/summary")).json() == ok(f.get(f.ops, "/summary", as_of=40)).json()


def test_a_team_reading_the_summary_as_of_is_as_before(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    base = f.get(f.t1, "/summary")
    got = f.get(f.t1, "/summary", as_of=5)
    assert got.status_code == base.status_code
    if base.status_code == 200:
        assert got.json()["day"] == 5


# --- deployments -----------------------------------------------------------------------------

def test_a_deployment_as_it_stood_each_day(make_fleet):
    m = history(make_fleet)
    f = m.fleet

    def at(deployment_id, day):
        r = ok(f.get(f.ops, f"/deployments/{deployment_id}", as_of=day)).json()["deployment"]
        return (r["criticality"], r["windows"], [(p["package"], p["version"]) for p in r["packages"]],
                r["last_scan_day"])

    assert at("d1", 0) == (3, [0, 3], [("libz", "1.0.0")], 0)
    assert at("d1", 1) == (3, [0, 3], [("libz", "1.0.0")], 0)
    assert at("d1", 2) == (3, [0, 3], [("libz", "1.0.5")], 2)
    assert at("d1", 7) == (3, [0, 3], [("libz", "1.1.0")], 5)
    assert at("d1", 8) == (3, [5], [("libz", "1.2.0")], 8)
    assert at("d1", 10) == (5, [5], [("libz", "1.2.0")], 8)
    assert at("d1", 12) == (5, [5], [("libz", "1.1.0")], 12)
    assert at("d1", 40) == (5, [5], [("libz", "1.1.0")], 12)
    assert at("d2", 3) == (5, [1, 4], [("libz", "1.0.0")], 0)
    assert at("d2", 4) == (2, [1, 4], [("libz", "1.0.0")], 0)
    assert at("d3", 9) == (1, list(range(7)), [], None)
    assert at("d3", 10) == (1, list(range(7)), [("libz", "1.0.0")], 10)
    now = ok(f.get(f.ops, "/deployments/d1")).json()
    assert ok(f.get(f.ops, "/deployments/d1", as_of=40)).json() == now


def test_a_team_reads_its_own_deployments_in_the_past(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    got = ok(f.get(f.t1, "/deployments/d1", as_of=2)).json()["deployment"]
    assert got["team_id"] == "t1" and got["last_scan_day"] == 2
    got = ok(f.get(f.t2, "/deployments/d2", as_of=0)).json()["deployment"]
    assert got["criticality"] == 5


def test_the_record_keeps_every_field_it_has_without_as_of(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    keys = set(ok(f.get(f.ops, "/deployments/d1")).json()["deployment"])
    for day in (0, 12, 40):
        assert set(ok(f.get(f.ops, "/deployments/d1", as_of=day)).json()["deployment"]) == keys


# --- everything against the model ------------------------------------------------------------

def test_every_day_of_the_history_against_the_model(make_fleet):
    m = history(make_fleet)
    compare(m.fleet, m.model)
    compare_past(m.fleet, m.model, range(DAYS))


def test_the_same_day_requests_are_all_in_the_end_of_day_state(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "libz", v, 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 50, 4)
    m.scan("d1", 4, {("wren", "libz"): "1.0.0"})
    assert len(rows_at(f, 4)) == 1
    m.scan("d1", 4, {("wren", "libz"): "1.1.0"})             # later on the same day: closed again
    assert rows_at(f, 4) == []
    assert rows_at(f, 3) == []
    m.scan("d1", 4, {("wren", "libz"): "1.0.0"})
    assert len(rows_at(f, 4)) == 1
    summary = ok(f.get(f.ops, "/summary", as_of=4)).json()
    assert summary["open_exposures"] == 1 and summary["day"] == 4
    assert rows_at(f, 3) == []


def test_days_with_no_request_read_as_the_end_of_the_day_before(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "libz", v, 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 50, 0)
    m.scan("d1", 2, {("wren", "libz"): "1.0.0"})
    m.release("wren", "libz", "1.2.0", 60)
    assert rows_at(f, 1) == []
    for day in range(2, 60):
        assert [r["opened_day"] for r in rows_at(f, day)] == [2]
        assert ok(f.get(f.ops, "/summary", as_of=day)).json()["day"] == day
    assert rows_at(f, 60)[0]["overdue"] is False
    compare_past(f, m.model, [0, 1, 2, 30, 59, 60])


# --- stability -------------------------------------------------------------------------------

def reads(f, days):
    out = {}
    for day in days:
        out[day] = (f.all_exposures(as_of=day),
                    ok(f.get(f.ops, "/summary", as_of=day)).json(),
                    [ok(f.get(f.ops, f"/deployments/{d}", as_of=day)).json() for d in ("d1", "d2", "d3")])
    return out


def test_the_past_does_not_change_when_later_requests_arrive(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    before = reads(f, range(0, 41))
    m.release("wren", "libz", "1.5.0", 41)
    m.scan("d2", 42, {("wren", "libz"): "1.5.0"})
    m.advisory("A3", "wren", "libz", [{"introduced": "1.5.0", "fixed": None}], 99, 43)
    m.scan("d3", 44, {("wren", "libz"): "1.5.0"})
    ok(f.change("d3", 45, criticality=5, windows=[0]), 200)
    m.model.change("d3", 45, criticality=5, windows=[0])
    m.exploit("A2", 46)
    m.plan(47, 3)
    after = reads(f, range(0, 41))
    for day in range(0, 41):
        assert after[day] == before[day], day
    compare_past(f, m.model, range(0, 48))


@pytest.mark.restarts
def test_the_past_survives_a_kill(make_fleet, restart):
    m = history(make_fleet)
    f = m.fleet
    before = reads(f, range(0, 41))
    restart()
    assert reads(f, range(0, 41)) == before
    m.scan("d2", 41, {("wren", "libz"): "1.2.0"})
    for day in (0, 3, 12, 40):
        assert reads(f, [day])[day] == before[day]
    compare_past(f, m.model, range(0, 42))


@pytest.mark.restarts
def test_the_past_after_a_kill_in_the_middle_of_a_quarter(make_fleet, restart):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "libz", v, 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": "1.1.0"}], 60, 0)
    m.scan("d1", 1, {("wren", "libz"): "1.0.0"})
    restart()
    m.scan("d1", 3, {("wren", "libz"): "1.1.0"})
    restart()
    compare_past(f, m.model, range(0, 4))
    assert len(rows_at(f, 2)) == 1 and rows_at(f, 3) == [] and rows_at(f, 0) == []
