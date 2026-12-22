"""Stage 3, "Requirements": a release may carry `requires`.

Requirement groups:
  S3.req.shape     a list of up to 10 requirements, each `{"package", "range"}` and nothing else
  S3.req.names     a package other than the release's own, at most once per release
  S3.req.ranges    ranges as stage 1 section 3, in the release's ecosystem's order
  S3.req.record    the release record always shows `requires`, `[]` when there is none; the
                   required package need not have a release
  S3.req.order     the body is checked before time and state; a refused release changes nothing
  S3.req.keys      replays and key reuse work as for every other POST; the record survives a kill
"""
from __future__ import annotations

import pytest

from api import error, ok
from conftest import std_reset
from versions2 import CHAINS, INVALID, order

ECOS = ("plain", "wren", "heron", "crane")
LOW = {"plain": "1.0.0", "wren": "1.0.0", "heron": "1.0", "crane": "1.0-1"}
HIGH = {"plain": "2.0.0", "wren": "2.0.0", "heron": "2.0", "crane": "2.0-1"}


def need(package="libz", introduced=None, fixed=None) -> dict:
    return {"package": package, "range": {"introduced": introduced, "fixed": fixed}}


def eco_of(eco):
    return None if eco == "plain" else eco


def by_package(rows):
    return sorted(rows, key=lambda r: r["package"])


# --- the record ----------------------------------------------------------------------------

def test_a_release_without_requires_shows_an_empty_list(fleet):
    got = ok(fleet.release("app", "1.0.0", 0), 201).json()
    assert got == {"release": {"ecosystem": "plain", "package": "app", "version": "1.0.0",
                               "day": 0, "requires": []}}


def test_an_empty_list_is_the_same_as_none(fleet):
    got = ok(fleet.release("app", "1.0.0", 0, requires=[]), 201).json()
    assert got["release"]["requires"] == []


@pytest.mark.parametrize("eco", ECOS)
def test_the_record_shows_the_requirements_as_written(fleet, eco):
    wanted = [need("libz", LOW[eco], HIGH[eco]), need("libq", None, HIGH[eco]),
              need("libr", LOW[eco], None), need("libs", None, None)]
    got = ok(fleet.release("app", LOW[eco], 2, eco_of(eco), requires=wanted), 201).json()
    record = got["release"]
    assert record["ecosystem"] == eco and record["package"] == "app"
    assert record["version"] == LOW[eco] and record["day"] == 2
    assert by_package(record["requires"]) == by_package(wanted)
    assert set(record) == {"ecosystem", "package", "version", "day", "requires"}


def test_a_requirement_keeps_its_versions_as_written(fleet):
    wanted = [need("libz", "1", "2.0.0.0")]
    got = ok(fleet.release("app", "1.0", 0, "heron", requires=wanted), 201).json()
    assert got["release"]["requires"] == wanted
    wanted = [need("libz", "0:1.0-0", "1:0.1")]
    got = ok(fleet.release("app", "1.0", 0, "crane", requires=wanted), 201).json()
    assert got["release"]["requires"] == wanted


def test_the_package_it_names_need_not_have_a_release(fleet):
    ok(fleet.release("app", "1.0.0", 0, requires=[need("never-released", "1.0.0", "2.0.0")]), 201)
    ok(fleet.release("never-released", "1.0.0", 0), 201)
    ok(fleet.release("app", "1.1.0", 0, requires=[need("ghost")]), 201)


def test_a_requirement_names_a_package_of_the_same_ecosystem_whatever_other_ecosystems_hold(fleet):
    got = ok(fleet.release("app", "1.0.0", 0, "wren", requires=[need("libz")]), 201).json()
    assert got["release"]["requires"] == [need("libz")]
    assert "ecosystem" not in got["release"]["requires"][0]
    # the same name in another ecosystem is another package, and nothing says it exists
    ok(fleet.release("app", "1.0.0", 0, "heron", requires=[need("libz")]), 201)


def test_ten_requirements_are_fine_and_eleven_are_not(fleet):
    ten = [need(f"lib{i}") for i in range(10)]
    got = ok(fleet.release("app", "1.0.0", 0, requires=ten), 201).json()
    assert by_package(got["release"]["requires"]) == by_package(ten)
    eleven = [need(f"lib{i}") for i in range(11)]
    error(fleet.release("app", "1.1.0", 0, requires=eleven), 422, "validation_failed")
    ok(fleet.release("app", "1.1.0", 0, requires=ten), 201)         # nothing was kept of it


# --- invalid bodies -------------------------------------------------------------------------

BAD_LISTS = [
    None, {}, "libz", 3, True, [None], ["libz"], [[]], [3], [{}],
    [{"package": "libz"}], [{"range": {"introduced": None, "fixed": None}}],
    [{"package": "libz", "range": None}], [{"package": "libz", "range": []}],
    [{"package": "libz", "range": "1.0.0"}], [{"package": "libz", "range": {}}],
    [{"package": "libz", "range": {"introduced": "1.0.0"}}],
    [{"package": "libz", "range": {"fixed": "2.0.0"}}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None, "also": 1}}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None}, "extra": True}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None}, "ecosystem": "plain"}],
    [{"package": "libz", "range": {"introduced": None, "fixed": None}, "version": "1.0.0"}],
    [{"package": 5, "range": {"introduced": None, "fixed": None}}],
    [{"package": None, "range": {"introduced": None, "fixed": None}}],
    [{"package": "", "range": {"introduced": None, "fixed": None}}],
    [{"package": "Libz", "range": {"introduced": None, "fixed": None}}],
    [{"package": "-libz", "range": {"introduced": None, "fixed": None}}],
    [{"package": "lib z", "range": {"introduced": None, "fixed": None}}],
    [{"package": "lib_z", "range": {"introduced": None, "fixed": None}}],
    [{"package": "a" * 65, "range": {"introduced": None, "fixed": None}}],
    [{"package": ["libz"], "range": {"introduced": None, "fixed": None}}],
    [{"package": "libz", "range": {"introduced": 1, "fixed": None}}],
    [{"package": "libz", "range": {"introduced": None, "fixed": True}}],
    [{"package": "libz", "range": {"introduced": "1.0.0", "fixed": "1.0.0"}}],
    [{"package": "libz", "range": {"introduced": "2.0.0", "fixed": "1.0.0"}}],
    [{"package": "libz", "range": {"introduced": "1.10.0", "fixed": "1.9.0"}}],
    [{"package": "libz", "range": {"introduced": "bad", "fixed": None}}],
    [{"package": "libz", "range": {"introduced": None, "fixed": "1.0"}}],
    [need("libz"), need("libz")],
    [need("libz", "1.0.0", "2.0.0"), need("libz", "3.0.0", "4.0.0")],
    [need("libz"), need("libq"), need("libz", None, "2.0.0")],
    [need("app")],
    [need("libz"), need("app", "1.0.0", "2.0.0")],
]


@pytest.mark.parametrize("bad", BAD_LISTS, ids=[f"{i:02}" for i in range(len(BAD_LISTS))])
def test_a_malformed_list_of_requirements_is_422_and_changes_nothing(fleet, bad):
    body = {"package": "app", "version": "1.0.0", "day": 0, "requires": bad}
    error(fleet.post(fleet.feed, "/releases", body), 422, "validation_failed")
    ok(fleet.release("app", "1.0.0", 0), 201)                       # it was never released


def test_a_package_may_not_require_itself_in_any_ecosystem(fleet):
    for eco in ECOS:
        error(fleet.release("app", LOW[eco], 0, eco_of(eco), requires=[need("app")]), 422,
              "validation_failed")
        error(fleet.release("app", LOW[eco], 0, eco_of(eco),
                            requires=[need("libz"), need("app", LOW[eco], HIGH[eco])]), 422,
              "validation_failed")


def test_a_package_may_require_a_package_of_another_name_that_is_this_ones_prefix(fleet):
    ok(fleet.release("app", "1.0.0", 0, requires=[need("app-core"), need("ap")]), 201)


@pytest.mark.parametrize("eco", ECOS)
def test_bounds_are_read_in_the_ecosystem_of_the_release(fleet, eco):
    good = [need("libz", LOW[eco], HIGH[eco])]
    ok(fleet.release("app", LOW[eco], 0, eco_of(eco), requires=good), 201)
    for text in INVALID[eco][:12]:
        if text == "":
            continue
        for side in ("introduced", "fixed"):
            body = need("libz", None, None)
            body["range"][side] = text
            error(fleet.release("app", HIGH[eco], 0, eco_of(eco), requires=[body]), 422,
                  "validation_failed")


@pytest.mark.parametrize("eco", ["wren", "heron", "crane"])
def test_a_range_is_ascending_in_the_ecosystems_order(fleet, eco):
    chain = [c[0] for c in CHAINS[eco]]
    low, high = chain[3], chain[-3]
    assert order(eco, low) < order(eco, high)
    ok(fleet.release("app", LOW[eco], 0, eco_of(eco), requires=[need("libz", low, high)]), 201)
    error(fleet.release("app", HIGH[eco], 0, eco_of(eco), requires=[need("libz", high, low)]),
          422, "validation_failed")
    for i, (a, b) in enumerate(zip(CHAINS[eco], CHAINS[eco][1:])):
        ok(fleet.release(f"p{i}", LOW[eco], 0, eco_of(eco),
                         requires=[need("libz", a[0], b[0])]), 201)
        error(fleet.release("pp", LOW[eco], 0, eco_of(eco), requires=[need("libz", b[0], a[0])]),
              422, "validation_failed")


@pytest.mark.parametrize("eco", ["heron", "crane", "wren"])
def test_different_spellings_of_one_version_are_not_a_range(fleet, eco):
    done = 0
    for chain in CHAINS[eco]:
        for other in chain[1:]:
            for lo, hi in ((chain[0], other), (other, chain[0])):
                error(fleet.release("app", LOW[eco], 0, eco_of(eco),
                                    requires=[need("libz", lo, hi)]), 422, "validation_failed")
                done += 1
    assert done


def test_a_range_may_be_open_on_either_side_or_both(fleet):
    ok(fleet.release("app", "1.0.0", 0, requires=[
        need("a", None, None), need("b", "1.0.0", None), need("c", None, "2.0.0"),
        need("d", "0.0.0", "0.0.1")]), 201)


# --- the order of checks --------------------------------------------------------------------

def test_the_body_is_checked_before_time_and_before_state(fleet):
    ok(fleet.release("app", "1.0.0", 5), 201)
    # a malformed list is 422 even on a stale day or for a release that exists
    error(fleet.release("app", "1.0.0", 1, requires=[need("app")]), 422, "validation_failed")
    error(fleet.release("app", "1.0.0", 5, requires=[need("app")]), 422, "validation_failed")
    error(fleet.release("app", "1.0.0", 1, requires=[need("a"), need("a")]), 422,
          "validation_failed")
    # a well-formed one is a state or time problem
    error(fleet.release("app", "1.0.0", 5, requires=[need("libz")]), 409, "already_released")
    error(fleet.release("app", "1.0.1", 1, requires=[need("libz")]), 409, "stale_time")


def test_the_caller_is_checked_before_the_body(fleet):
    body = {"package": "app", "version": "1.0.0", "day": 0, "requires": [need("app")]}
    error(fleet.post(fleet.scanner, "/releases", body), 403, "forbidden")
    error(fleet.post(fleet.t1, "/releases", body), 403, "forbidden")
    error(fleet.post("nobody", "/releases", body), 401, "unauthenticated")
    error(fleet.post(None, "/releases", body), 401, "unauthenticated")


def test_a_refused_release_does_not_move_time(fleet):
    error(fleet.release("app", "1.0.0", 40, requires=[need("app")]), 422, "validation_failed")
    assert fleet.summary()["day"] == 0
    ok(fleet.release("app", "1.0.0", 0), 201)


def test_requires_on_other_requests_is_an_unknown_field(fleet):
    body = {"advisory_id": "A1", "package": "libz", "ranges": [{"introduced": None, "fixed": None}],
            "severity": 1, "likelihood": 1, "day": 0, "requires": []}
    error(fleet.post(fleet.feed, "/advisories", body), 422, "validation_failed")
    error(fleet.post(fleet.feed, "/yanks", {"package": "libz", "version": "1.0.0", "day": 0,
                                            "requires": []}), 422, "validation_failed")
    error(fleet.post(fleet.scanner, "/deployments/d1/scans",
                     {"day": 0, "packages": [{"package": "libz", "version": "1.0.0",
                                              "requires": []}]}), 422, "validation_failed")


# --- keys, replays, restarts ----------------------------------------------------------------

def test_the_same_key_and_body_replays_the_same_answer(fleet):
    wanted = [need("libz", "1.0.0", "2.0.0"), need("libq")]
    first = fleet.release("app", "1.0.0", 0, requires=wanted, key="k-requires-1")
    ok(first, 201)
    again = fleet.release("app", "1.0.0", 0, requires=wanted, key="k-requires-1")
    assert again.status_code == 201 and again.content == first.content
    ok(fleet.release("app", "1.1.0", 1), 201)                       # time moved on: still a replay
    again = fleet.release("app", "1.0.0", 0, requires=wanted, key="k-requires-1")
    assert again.status_code == 201 and again.content == first.content


def test_the_same_key_with_other_requirements_is_key_reuse(fleet):
    ok(fleet.release("app", "1.0.0", 0, requires=[need("libz")], key="k-requires-2"), 201)
    error(fleet.release("app", "1.0.0", 0, requires=[need("libq")], key="k-requires-2"), 409,
          "idempotency_key_reuse")
    error(fleet.release("app", "1.0.0", 0, requires=[], key="k-requires-2"), 409,
          "idempotency_key_reuse")
    error(fleet.release("app", "1.0.0", 0, key="k-requires-2"), 409, "idempotency_key_reuse")
    error(fleet.release("app", "1.0.0", 0, requires=[need("libz", None, "2.0.0")],
                        key="k-requires-2"), 409, "idempotency_key_reuse")


def test_a_second_release_of_a_version_is_refused_whatever_it_requires(fleet):
    ok(fleet.release("app", "1.0.0", 0, requires=[need("libz")]), 201)
    error(fleet.release("app", "1.0.0", 0, requires=[need("libq")]), 409, "already_released")
    error(fleet.release("app", "1.0.0", 0), 409, "already_released")
    error(fleet.release("app", "1.0.0", 0, requires=[need("libz")]), 409, "already_released")


def test_a_refusal_with_requires_is_replayed(fleet):
    ok(fleet.release("app", "1.0.0", 0), 201)
    first = error(fleet.release("app", "1.0.0", 0, requires=[need("libz")], key="k-r3"), 409,
                  "already_released")
    again = fleet.release("app", "1.0.0", 0, requires=[need("libz")], key="k-r3")
    assert again.status_code == 409 and again.content == first.content


def test_equivalent_spellings_of_a_release_are_the_same_release(fleet):
    ok(fleet.release("app", "1.0", 0, "heron", requires=[need("libz")]), 201)
    error(fleet.release("app", "1.0.0", 0, "heron", requires=[need("libq")]), 409,
          "already_released")


@pytest.mark.restarts
def test_requirements_survive_a_kill(fleet, restart):
    wanted = [need("libz", "1.0.0", "2.0.0"), need("libq", None, "1.5.0")]
    first = ok(fleet.release("app", "1.0.0", 0, requires=wanted, key="k-r4"), 201)
    restart()
    again = fleet.release("app", "1.0.0", 0, requires=wanted, key="k-r4")
    assert again.status_code == 201 and again.content == first.content
    error(fleet.release("app", "1.0.0", 0, requires=wanted), 409, "already_released")


def test_the_release_document_is_not_an_object_with_requires_at_the_top_only(fleet):
    """`requires` belongs to the release body; one inside a requirement is an unknown field."""
    body = {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [{"package": "libz", "range": {"introduced": None, "fixed": None},
                          "requires": []}]}
    error(fleet.post(fleet.feed, "/releases", body), 422, "validation_failed")


def test_a_big_fleet_of_requirements_stays_quick(make_fleet):
    body = std_reset()
    f = make_fleet(body)
    for i in range(300):
        ok(f.release(f"app{i:03}", "1.0.0", 0, requires=[need(f"lib{j}", "1.0.0", "2.0.0")
                                                          for j in range(10)]), 201)
    assert f.api.slowest < 1.0
