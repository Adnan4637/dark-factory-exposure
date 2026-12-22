"""Stage 3, "Upgrades": `POST /_test/import` takes a stage 2 export, and the service's own.

Requirement groups:
  S3.import2        an export of the accepted stage 2 service is imported: its releases require
                    nothing, ecosystems are kept, the quarter continues, tokens, the highest day,
                    plans, yanks and freezes carry over
  S3.import2.replay a response completed before the export is repeated exactly as it was, with no
                    `requires` or `via` added to it
  S3.import2.asof   after such an import `as_of` must be at least the highest day the document
                    records; earlier is 422 validation_failed
  S3.import3        a stage 3 export restores everything: requirements, via and the whole past
The stage 1 export keeps working through stage 3 (test_23_import runs against this service too).
These checks need the accepted stage 2 service (EXPOSURE_PREVIOUS2_URL; run_tests.sh starts it).
"""
from __future__ import annotations

import pytest

from api import error, ok, scrub
from conftest import std_reset
from mirror import Mirror, compare, compare_past
from test_23_import import (do_import, export, move_to, record, replay_all, snapshot,
                            stage_two_history)
from test_33_as_of import history, reads

ADV = ("A1", "A2", "A3", "A4")


def need(package, introduced=None, fixed=None) -> tuple:
    return (package, introduced, fixed)


def imported(make_previous2, fleet):
    """The stage 2 history on the accepted stage 2 service, then its export imported into the
    stage 3 service. Returns (model, stage-3 fleet, log of the answers, stage-2 snapshot)."""
    log: list = []
    old = make_previous2()
    m = stage_two_history(old, log)
    before = snapshot(old, advisories=ADV)
    document = export(old)
    new = move_to(old, fleet.api)
    do_import(new, document)
    m.fleet = new
    m.model.imported = m.model.highest
    return m, new, log, before


# --- the document of the accepted stage 2 service --------------------------------------------

@pytest.mark.upgrade
def test_a_stage_two_export_imports_and_reads_the_same_with_nothing_required(make_previous2,
                                                                             fleet):
    m, new, _, before = imported(make_previous2, fleet)
    after = snapshot(new, advisories=ADV)
    assert scrub(after, 2) == before
    assert after["exposures"], "the history has open exposures"
    for row in after["exposures"]:
        assert row["via"] == [row["package"]]               # nothing requires anything
    compare(new, m.model)


@pytest.mark.upgrade
def test_responses_completed_before_the_export_are_replayed_exactly(make_previous2, fleet):
    m, new, log, _ = imported(make_previous2, fleet)
    assert len(log) > 30
    replay_all(new, log, plain_only=False)
    for e in log:
        assert b'"via"' not in e.content and b'"requires"' not in e.content


@pytest.mark.upgrade
@pytest.mark.restarts
def test_the_imported_responses_and_state_survive_a_kill(make_previous2, fleet, restart):
    m, new, log, _ = imported(make_previous2, fleet)
    restart()
    replay_all(new, log, plain_only=False)
    compare(new, m.model)
    error(new.get(new.ops, "/summary", as_of=3), 422, "validation_failed")      # still imported
    ok(new.get(new.ops, "/summary", as_of=m.model.highest))


@pytest.mark.upgrade
def test_tokens_the_highest_day_plans_yanks_and_freezes_carry_over(make_previous2, fleet):
    m, new, _, _ = imported(make_previous2, fleet)
    highest = m.model.highest
    assert new.summary()["day"] == highest == 5
    ok(new.get("t2-b", "/deployments/d2"), 200)             # the rotated token of the history
    error(new.get("t2-tok", "/deployments/d2"), 401, "unauthenticated")
    error(new.release("libz", "9.9.9", highest - 1, "wren"), 409, "stale_time")
    error(new.plan(highest, 1), 409, "already_planned")
    error(new.yank("libz", "1.1", highest, "heron"), 409, "already_yanked")
    error(new.release("libz", "1.0.0", highest, "wren"), 409, "already_released")
    error(new.release("libz", "1.0.0.0", highest, "heron"), 409, "already_released")
    # d1 is frozen on days 4 to 6 (told on day 3): nothing is planned for it on day 6
    plan = m.plan(6, 9)
    assert all(u["deployment_id"] != "d1" for u in plan)
    # the yanked heron release is never planned
    assert all(not (u["package"] == "libz" and u["version"] == "1.1" and u["ecosystem"] == "heron")
               for u in plan)


# --- as_of after such an import --------------------------------------------------------------

@pytest.mark.upgrade
def test_as_of_must_be_at_least_the_highest_day_the_document_records(make_previous2, fleet):
    m, new, _, _ = imported(make_previous2, fleet)
    highest = m.model.highest
    for day in range(0, highest):
        error(new.exposures(as_of=day), 422, "validation_failed")
        error(new.get(new.ops, "/summary", as_of=day), 422, "validation_failed")
        error(new.get(new.ops, "/deployments/d1", as_of=day), 422, "validation_failed")
    ok(new.exposures(as_of=highest))
    assert ok(new.get(new.ops, "/summary", as_of=highest)).json() == new.summary()
    assert new.all_exposures(as_of=highest) == new.all_exposures()
    assert ok(new.get(new.ops, "/deployments/d1", as_of=highest)).json() == \
        ok(new.get(new.ops, "/deployments/d1")).json()
    error(new.exposures(as_of=highest + 1), 422, "validation_failed")


@pytest.mark.upgrade
def test_as_of_works_from_the_imported_day_on_and_the_earlier_days_stay_refused(
        make_previous2, fleet):
    m, new, _, _ = imported(make_previous2, fleet)
    highest = m.model.highest
    m.release("wren", "libz", "2.1.0", highest)              # the same day, after the import
    m.scan("d3", highest, {("wren", "libz"): "2.1.0"})
    m.release("wren", "libz", "2.2.0", highest + 3)
    m.advisory("W2", "wren", "libz", [{"introduced": "2.0.0", "fixed": "2.2.0"}], 92, highest + 3)
    m.scan("d2", highest + 5, {("wren", "libz"): "2.1.0"})
    for day in range(0, highest):
        error(new.exposures(as_of=day), 422, "validation_failed")
        error(new.get(new.ops, "/deployments/d3", as_of=day), 422, "validation_failed")
    compare_past(new, m.model, range(highest, highest + 6))
    compare(new, m.model)


@pytest.mark.upgrade
def test_the_quarter_continues_on_stage_three_with_every_new_feature(make_previous2, fleet):
    m, new, log, _ = imported(make_previous2, fleet)
    highest = m.model.highest
    # a new release that requires an imported package, whose imported releases require nothing
    m.release("wren", "app", "1.0.0", highest + 1, [need("libz", "1.0.0", "2.0.0")])
    m.release("wren", "app", "2.0.0", highest + 1, [need("libz", "2.0.0", None)])
    m.scan("d1", highest + 1, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0",
                               ("heron", "libz"): "1.0", ("plain", "libz"): "1.0.0"})
    compare(new, m.model)
    rows = new.all_exposures(deployment_id="d1", ecosystem="wren")
    assert rows and all(r["via"] == ["app"] for r in rows if r["package"] == "libz")
    plan = m.plan(highest + 2, 6)
    assert isinstance(plan, list)
    compare_past(new, m.model, range(highest, highest + 3))
    replay_all(new, log, plain_only=False)


@pytest.mark.upgrade
def test_the_imported_state_replaces_what_stage_three_had(make_previous2, fleet):
    old = make_previous2()
    m = stage_two_history(old, [])
    ok(fleet.release("libz", "1.0.0", 1, "wren", requires=[{"package": "x", "range":
                                                           {"introduced": None, "fixed": None}}]),
       201)
    ok(fleet.yank("libz", "1.0.0", 1, "wren"), 200)
    ok(fleet.freeze("d1", 5, 6, 5), 201)
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    assert new.summary()["day"] == 5
    m.fleet = new
    compare(new, m.model)
    ok(new.release("app", "1.0.0", 5, "crane", requires=[]), 201)       # not released before


@pytest.mark.upgrade
@pytest.mark.parametrize("junk", [{}, [], None, "x", 12, True, {"teams": []}, [1, 2, 3]])
def test_junk_is_still_422_and_changes_nothing(make_previous2, fleet, junk):
    old = make_previous2()
    stage_two_history(old, [])
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    before = snapshot(new, advisories=ADV)
    error(new.api.post("/_test/import", junk, key=None, timeout=10.0), 422, "validation_failed")
    assert snapshot(new, advisories=ADV) == before
    error(new.exposures(as_of=0), 422, "validation_failed")


@pytest.mark.upgrade
def test_importing_the_same_stage_two_document_twice_changes_nothing(make_previous2, fleet):
    old = make_previous2()
    stage_two_history(old, [])
    document = export(old)
    new = move_to(old, fleet.api)
    do_import(new, document)
    first = snapshot(new, advisories=ADV)
    do_import(new, document)
    assert snapshot(new, advisories=ADV) == first
    again = export(new)                                     # stage 3's own format now
    do_import(new, again)
    assert snapshot(new, advisories=ADV) == first


# --- the service's own export ----------------------------------------------------------------

def test_a_stage_three_export_restores_requirements_via_and_the_whole_past(make_fleet):
    m = history(make_fleet)
    f = m.fleet
    ok(f.release("app", "1.0.0", 40, "wren", requires=[{"package": "libz", "range":
                                                        {"introduced": None, "fixed": None}}]), 201)
    m.release("wren", "libz", "1.9.0", 40)
    before = reads(f, range(0, 41))
    rows = f.all_exposures()
    document = export(f)
    ok(f.release("libz", "7.0.0", 41, "wren"), 201)         # to be dropped by the import
    do_import(f, document)
    assert reads(f, range(0, 41)) == before
    assert f.all_exposures() == rows
    error(f.exposures(as_of=41), 422, "validation_failed")
    error(f.release("app", "1.0.0", 40, "wren", requires=[]), 409, "already_released")
    ok(f.release("libz", "7.0.0", 41, "wren"), 201)


def test_a_stage_three_export_keeps_the_releases_requirements_for_via(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    f = m.fleet
    m.release("wren", "libz", "1.0.0", 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "tool", "1.0.0", 0, [need("libz"), need("app")])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 1, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0",
                     ("wren", "tool"): "1.0.0"})
    assert f.all_exposures()[0]["via"] == ["tool"]
    do_import(f, export(f))
    assert f.all_exposures()[0]["via"] == ["tool"]
    compare_past(f, m.model, [0, 1])
    m.scan("d2", 2, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0"})
    compare(f, m.model)
    assert [r["via"] for r in f.all_exposures(deployment_id="d2")] == [["app"]]


def test_the_responses_of_a_stage_three_quarter_are_replayed_after_its_own_import(make_fleet):
    log: list = []
    body = std_reset()
    f = record(make_fleet(body), log)
    m = Mirror(f, body)
    m.release("wren", "libz", "1.0.0", 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz", "1.0.0", "2.0.0")])
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 60, 0)
    m.scan("d1", 1, {("wren", "libz"): "1.0.0", ("wren", "app"): "1.0.0"})
    error(f.release("libz", "1.0.0", 1, "wren"), 409, "already_released")
    error(f.release("x", "1.0.0", 1, "wren", requires=[{"package": "x", "range":
                                                        {"introduced": None, "fixed": None}}]),
          422, "validation_failed")
    m.plan(2, 3)
    kept = list(log)
    assert len(kept) >= 7
    do_import(f, export(f))
    replay_all(f, kept, plain_only=False)
    compare(f, m.model)


@pytest.mark.restarts
def test_an_imported_past_survives_a_kill(make_fleet, restart):
    m = history(make_fleet)
    f = m.fleet
    document = export(f)
    do_import(f, document)
    before = reads(f, range(0, 41))
    restart()
    assert reads(f, range(0, 41)) == before
    compare_past(f, m.model, range(0, 41))


# --- the floor after a stage 1 import (the band's reading: the document records a highest day) ---

@pytest.mark.upgrade
def test_as_of_has_the_same_floor_after_a_stage_one_import(make_previous, fleet):
    from test_23_import import stage_one_history
    old = make_previous()
    m = stage_one_history(old, [])
    new = move_to(old, fleet.api)
    do_import(new, export(old))
    highest = new.summary()["day"]
    assert highest == 4
    for day in range(0, highest):
        error(new.exposures(as_of=day), 422, "validation_failed")
        error(new.get(new.ops, "/summary", as_of=day), 422, "validation_failed")
        error(new.get(new.ops, "/deployments/d1", as_of=day), 422, "validation_failed")
    assert new.all_exposures(as_of=highest) == new.all_exposures()
    ok(new.get(new.ops, "/deployments/d1", as_of=highest))
    error(new.exposures(as_of=highest + 1), 422, "validation_failed")
