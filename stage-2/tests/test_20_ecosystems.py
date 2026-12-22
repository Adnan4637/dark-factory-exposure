"""Stage 2, "Ecosystems" and "Versions".

Requirement groups:
  S2.eco       a package is its ecosystem and name; plain by default; any other value is 422
  S2.records   every record naming a package carries its ecosystem; package order
  S2.filter    GET /exposures?ecosystem=
  S2.grammar   each ecosystem's version text; at most 64 characters; 422 otherwise
  S2.order     each ecosystem's order, equality of different spellings, ranges in the order
  S2.asgiven   versions are kept as the request wrote them
"""
from __future__ import annotations

import pytest

from api import error, ok, subset
from conftest import std_reset
from versions2 import CHAINS, ECOSYSTEMS, INVALID, of_length, order, valid

NON_PLAIN = ("wren", "heron", "crane")
FIRST = {"plain": "1.0.0", "wren": "1.0.0", "heron": "1.0", "crane": "1.0-1"}
SECOND = {"plain": "1.1.0", "wren": "1.1.0", "heron": "1.1", "crane": "1.1-1"}


def fleet_of(make_fleet, n: int):
    body = std_reset()
    body["deployments"] = [{"deployment_id": f"d{i:03}", "team_id": "t1", "criticality": 1,
                            "windows": [0]} for i in range(n)]
    return make_fleet(body)


# --- ecosystems -----------------------------------------------------------------------------

def test_no_ecosystem_means_plain_and_records_say_so(fleet):
    got = ok(fleet.release("libz", "1.0.0", 3), 201).json()
    assert got == {"release": {"ecosystem": "plain", "package": "libz", "version": "1.0.0",
                               "day": 3}}
    got = ok(fleet.release("libz", "1.0.1", 3, ecosystem="plain"), 201).json()
    assert got["release"]["ecosystem"] == "plain"
    adv = ok(fleet.advisory("A1", day=3), 201).json()["advisory"]
    assert adv["ecosystem"] == "plain"
    assert fleet.advisory_record("A1")["ecosystem"] == "plain"
    got = ok(fleet.scan("d1", 3, {"libz": "1.0.0"}), 200).json()["deployment"]
    assert got["packages"] == [{"ecosystem": "plain", "package": "libz", "version": "1.0.0"}]
    row = fleet.all_exposures()[0]
    assert (row["ecosystem"], row["package"]) == ("plain", "libz")


@pytest.mark.parametrize("eco", NON_PLAIN)
def test_records_carry_the_ecosystem(fleet, eco):
    a, b = FIRST[eco], SECOND[eco]
    got = ok(fleet.release("libz", a, 0, eco), 201).json()
    assert got == {"release": {"ecosystem": eco, "package": "libz", "version": a, "day": 0}}
    ok(fleet.release("libz", b, 0, eco), 201)
    adv = ok(fleet.advisory("A1", ecosystem=eco, ranges=[{"introduced": None, "fixed": b}],
                            severity=75), 201).json()["advisory"]
    assert adv["ecosystem"] == eco and adv["package"] == "libz"
    assert fleet.advisory_record("A1")["ecosystem"] == eco
    got = ok(fleet.scan("d1", 0, {f"{eco}/libz": a}), 200).json()["deployment"]
    assert got["packages"] == [{"ecosystem": eco, "package": "libz", "version": a}]
    assert fleet.deployment("d1", token=fleet.t1)["packages"][0]["ecosystem"] == eco
    row = fleet.all_exposures()[0]
    want = {"deployment_id": "d1", "advisory_id": "A1", "ecosystem": eco, "package": "libz",
            "version": a, "opened_day": 0, "fix_by": 30, "exploited": False, "overdue": False}
    assert subset(row, want) == want
    plan = ok(fleet.plan(0, 3), 201).json()["plan"]["upgrades"]
    assert plan == [{"deployment_id": "d1", "ecosystem": eco, "package": "libz", "version": b}]


@pytest.mark.parametrize("value", ["pip", "Wren", "WREN", "Plain", "", " wren", "wren ", "npm",
                                   5, True, ["wren"], {"e": "wren"}, "wren\n", "crane2"])
def test_any_other_ecosystem_is_422(fleet, value):
    fleet.release("libz", "1.0.0", 0)
    bodies = [
        (fleet.feed, "/releases", {"ecosystem": value, "package": "libz", "version": "1.0.0",
                                   "day": 0}),
        (fleet.feed, "/advisories", {"advisory_id": "A1", "ecosystem": value, "package": "libz",
                                     "ranges": [{"introduced": None, "fixed": None}],
                                     "severity": 5, "likelihood": 5, "day": 0}),
        (fleet.scanner, "/deployments/d1/scans",
         {"day": 0, "packages": [{"ecosystem": value, "package": "libz", "version": "1.0.0"}]}),
        (fleet.feed, "/yanks", {"ecosystem": value, "package": "libz", "version": "1.0.0",
                                "day": 0}),
    ]
    for token, path, body in bodies:
        error(fleet.post(token, path, body), 422, "validation_failed")
    assert fleet.summary()["day"] == 0


@pytest.mark.parametrize("value", ["pip", "Wren", "", "plain,wren", "wren ", "all", "0"])
def test_a_bad_ecosystem_filter_is_422(fleet, value):
    error(fleet.exposures(ecosystem=value), 422, "validation_failed")
    error(fleet.exposures(fleet.t1, ecosystem=value), 422, "validation_failed")


def test_same_name_in_two_ecosystems_is_two_packages(fleet):
    for eco in ECOSYSTEMS:
        ok(fleet.release("libz", FIRST[eco], 0, eco), 201)       # no already_released
    error(fleet.release("libz", FIRST["wren"], 0, "wren"), 409, "already_released")
    ok(fleet.advisory("A1", ecosystem="wren", ranges=[{"introduced": None, "fixed": None}]), 201)
    ok(fleet.scan("d1", 0, {"libz": "1.0.0", "wren/libz": "1.0.0", "crane/libz": "1.0-1"}), 200)
    rows = fleet.all_exposures()
    assert [(r["ecosystem"], r["package"]) for r in rows] == [("wren", "libz")]
    # a version released in one ecosystem is not released in another
    error(fleet.scan("d2", 0, {"wren/libz": "9.0.0"}), 409, "unknown_release")
    error(fleet.scan("d2", 0, {"heron/libz": "1.5"}), 409, "unknown_release")
    ok(fleet.release("onlyplain", "1.0.0", 0), 201)
    error(fleet.scan("d2", 0, {"wren/onlyplain": "1.0.0"}), 409, "unknown_release")
    ok(fleet.scan("d2", 0, {"onlyplain": "1.0.0"}), 200)


def test_advisories_apply_only_to_their_ecosystem(fleet):
    for eco in ECOSYSTEMS:
        ok(fleet.release("libz", FIRST[eco], 0, eco), 201)
        ok(fleet.advisory(f"A-{eco}", ecosystem=eco,
                          ranges=[{"introduced": None, "fixed": None}]), 201)
    ok(fleet.scan("d1", 0, {"libz": FIRST["plain"]}), 200)
    ok(fleet.scan("d2", 0, {"wren/libz": FIRST["wren"]}), 200)
    ok(fleet.scan("d3", 0, {"heron/libz": FIRST["heron"], "crane/libz": FIRST["crane"]}), 200)
    got = {(r["deployment_id"], r["advisory_id"]) for r in fleet.all_exposures()}
    assert got == {("d1", "A-plain"), ("d2", "A-wren"), ("d3", "A-heron"), ("d3", "A-crane")}


def test_packages_are_ordered_by_ecosystem_then_package_as_strings(fleet):
    rows = [("wren", "a"), ("plain", "b"), ("crane", "z"), ("heron", "a"), ("plain", "a"),
            ("crane", "10"), ("crane", "9"), ("wren", "a0")]
    for eco, name in rows:
        ok(fleet.release(name, FIRST[eco], 0, eco), 201)
    ok(fleet.scan("d1", 0, [{"ecosystem": e, "package": n, "version": FIRST[e]}
                            for e, n in reversed(rows)]), 200)
    got = [(p["ecosystem"], p["package"]) for p in fleet.deployment("d1")["packages"]]
    assert got == sorted(rows)
    assert got[0] == ("crane", "10") and got[-1] == ("wren", "a0")


def test_a_package_listed_twice_in_a_scan_is_422_even_across_spellings_of_plain(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.release("libz", "1.0.0", 0, "wren"), 201)
    row = {"package": "libz", "version": "1.0.0"}
    error(fleet.scan("d1", 0, [row, {**row, "ecosystem": "plain"}]), 422, "validation_failed")
    error(fleet.scan("d1", 0, [{**row, "ecosystem": "wren"}, {**row, "ecosystem": "wren"}]),
          422, "validation_failed")
    ok(fleet.scan("d1", 0, [row, {**row, "ecosystem": "wren"}]), 200)


# --- the ecosystem filter ---------------------------------------------------------------------

def test_exposure_filter_by_ecosystem_with_paging_and_scope(make_fleet):
    f = fleet_of(make_fleet, 6)
    for eco in ECOSYSTEMS:
        ok(f.release("libz", FIRST[eco], 0, eco), 201)
        ok(f.release("libq", FIRST[eco], 0, eco), 201)
        for pkg in ("libz", "libq"):
            ok(f.advisory(f"{pkg}-{eco}", pkg, ecosystem=eco,
                          ranges=[{"introduced": None, "fixed": None}]), 201)
    for i in range(6):
        packages = {f"{eco}/{pkg}": FIRST[eco] for eco in ECOSYSTEMS for pkg in ("libz", "libq")}
        ok(f.scan(f"d{i:03}", 0, packages), 200)
    everything = f.all_exposures()
    assert len(everything) == 6 * 8
    for eco in ECOSYSTEMS:
        only = f.all_exposures(ecosystem=eco)
        assert only == [r for r in everything if r["ecosystem"] == eco]
        assert len(only) == 12
        paged = f.all_exposures(ecosystem=eco, limit=5)
        assert paged == only
        page = ok(f.exposures(ecosystem=eco, limit=12)).json()
        assert len(page["exposures"]) == 12 and page["has_more"] is False
        page = ok(f.exposures(ecosystem=eco, limit=11)).json()
        assert len(page["exposures"]) == 11 and page["has_more"] is True
        one = ok(f.exposures(ecosystem=eco, deployment_id="d003")).json()["exposures"]
        assert {(r["deployment_id"], r["ecosystem"]) for r in one} == {("d003", eco)}
        assert len(one) == 2
    assert f.all_exposures(token=f.t1, ecosystem="wren") == [
        r for r in everything if r["ecosystem"] == "wren"]


# --- grammar --------------------------------------------------------------------------------

@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_every_valid_spelling_is_accepted_in_a_release_scan_and_range(make_fleet, eco):
    spellings = [s for group in CHAINS[eco] for s in group]
    f = fleet_of(make_fleet, 1)
    seen = set()
    for s in spellings:
        key = order(eco, s)
        want = 409 if key in seen else 201
        got = f.release("libz", s, 0, None if eco == "plain" else eco)
        assert got.status_code == want, (eco, s, got.text)
        seen.add(key)
    for n, s in enumerate(spellings[:12]):
        got = f.advisory(f"A{n}", ecosystem=None if eco == "plain" else eco,
                         ranges=[{"introduced": None, "fixed": s}])
        assert got.status_code == 201, (eco, s, got.text)
        assert got.json()["advisory"]["ranges"] == [{"introduced": None, "fixed": s}]
    ok(f.scan("d000", 0, [{"ecosystem": eco, "package": "libz", "version": spellings[-1]}]), 200)


@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_invalid_text_is_422_in_a_release_a_range_and_a_scan(fleet, eco):
    known = FIRST[eco]
    ok(fleet.release("libz", known, 0, eco), 201)
    for bad in INVALID[eco]:
        error(fleet.release("libz", bad, 0, eco), 422, "validation_failed")
        error(fleet.advisory("A1", ecosystem=eco, ranges=[{"introduced": bad, "fixed": None}]),
              422, "validation_failed")
        error(fleet.advisory("A1", ecosystem=eco, ranges=[{"introduced": None, "fixed": bad}]),
              422, "validation_failed")
        error(fleet.scan("d1", 0, [{"ecosystem": eco, "package": "libz", "version": bad}]),
              422, "validation_failed")
    assert fleet.summary()["day"] == 0


def test_a_version_valid_in_one_ecosystem_is_422_in_another(fleet):
    cases = [("plain", "1.0"), ("plain", "1.0.0-rc.1"), ("plain", "1!1.0.0"), ("wren", "1.0"),
             ("wren", "1!1.0.0"), ("heron", "1.0-1"), ("heron", "1.0.0-rc.1"),
             ("crane", "1.0.0-rc.1-1"), ("crane", "1:2:3")]
    for eco, text in cases:
        assert not valid(eco, text), (eco, text)
        error(fleet.release("libz", text, 0, eco), 422, "validation_failed")
    # the same text is fine where it is valid
    ok(fleet.release("libz", "1.0", 0, "heron"), 201)
    ok(fleet.release("libz", "1.0-1", 0, "crane"), 201)
    ok(fleet.release("libz", "1.0.0-rc.1", 0, "wren"), 201)


@pytest.mark.parametrize("eco", NON_PLAIN)
def test_a_version_of_64_characters_is_accepted_and_65_is_422(fleet, eco):
    at64, at65 = of_length(eco, 64), of_length(eco, 65)
    assert valid(eco, at64) and len(at64) == 64 and len(at65) == 65
    ok(fleet.release("libz", at64, 0, eco), 201)
    error(fleet.release("libz", at65, 0, eco), 422, "validation_failed")
    error(fleet.advisory("A1", ecosystem=eco, ranges=[{"introduced": None, "fixed": at65}]),
          422, "validation_failed")
    error(fleet.scan("d1", 0, [{"ecosystem": eco, "package": "libz", "version": at65}]),
          422, "validation_failed")
    ok(fleet.scan("d1", 0, [{"ecosystem": eco, "package": "libz", "version": at64}]), 200)
    assert fleet.deployment("d1")["packages"][0]["version"] == at64


@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_versions_are_text_and_not_numbers(fleet, eco):
    for bad in (1, 1.5, None, True, ["1.0.0"], {"v": "1.0.0"}):
        error(fleet.post(fleet.feed, "/releases", {"ecosystem": eco, "package": "libz",
                                                   "version": bad, "day": 0}),
              422, "validation_failed")


@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_range_bounds_must_ascend_in_the_ecosystems_order(fleet, eco):
    chain = CHAINS[eco]
    low, high = chain[1][0], chain[-1][-1]
    ok(fleet.advisory("A1", ecosystem=eco, ranges=[{"introduced": low, "fixed": high}]), 201)
    error(fleet.advisory("A2", ecosystem=eco, ranges=[{"introduced": high, "fixed": low}]),
          422, "validation_failed")
    for group in chain:
        error(fleet.advisory("A3", ecosystem=eco,
                             ranges=[{"introduced": group[0], "fixed": group[0]}]),
              422, "validation_failed")                         # equal is not older
        if len(group) > 1:
            error(fleet.advisory("A3", ecosystem=eco,
                                 ranges=[{"introduced": group[0], "fixed": group[-1]}]),
                  422, "validation_failed")                     # the same version, written twice
    # open-ended ranges stay fine
    ok(fleet.advisory("A4", ecosystem=eco, ranges=[{"introduced": high, "fixed": None}]), 201)


# --- order and equality -------------------------------------------------------------------------

@pytest.mark.parametrize("eco", ECOSYSTEMS)
def test_order_and_equality_of_every_spelling(make_fleet, eco):
    """Every spelling runs on its own deployment. For every group g there is an advisory
    `older than g` and one `g or newer`; each deployment must be exposed to exactly the
    advisories its place in the chain says. Writing a version twice is already_released."""
    chain = CHAINS[eco]
    spellings = [(g, s) for g, group in enumerate(chain) for s in group]
    f = fleet_of(make_fleet, len(spellings))
    given = None if eco == "plain" else eco
    for group in chain:
        ok(f.release("libz", group[0], 0, given), 201)
        for other in group[1:]:
            error(f.release("libz", other, 0, given), 409, "already_released")
    for i, group in enumerate(chain):
        bound = group[-1]
        ok(f.advisory(f"lo{i:02}", ecosystem=given,
                      ranges=[{"introduced": None, "fixed": bound}]), 201)
        ok(f.advisory(f"hi{i:02}", ecosystem=given,
                      ranges=[{"introduced": bound, "fixed": None}]), 201)
    for k, (_, s) in enumerate(spellings):
        ok(f.scan(f"d{k:03}", 0, [{"ecosystem": eco, "package": "libz", "version": s}]), 200)
    want = set()
    for k, (g, _) in enumerate(spellings):
        for i in range(len(chain)):
            want.add((f"d{k:03}", f"{'lo' if g < i else 'hi'}{i:02}"))
    got = {(r["deployment_id"], r["advisory_id"]) for r in f.all_exposures()}
    assert got == want, sorted(got ^ want)[:8]
    # the version shown is the one the scan wrote
    versions = {r["deployment_id"]: r["version"] for r in f.all_exposures()}
    assert [versions[f"d{k:03}"] for k in range(len(spellings))] == [s for _, s in spellings]


def test_a_version_released_in_one_spelling_can_be_scanned_in_another(fleet):
    ok(fleet.release("libz", "2.0", 0, "heron"), 201)
    ok(fleet.release("libz", "1.0", 0, "heron"), 201)
    ok(fleet.advisory("A1", ecosystem="heron", ranges=[{"introduced": None, "fixed": "2.0.0"}]),
       201)
    got = ok(fleet.scan("d1", 0, {"heron/libz": "1.0.0.0"}), 200).json()["deployment"]
    assert got["packages"][0]["version"] == "1.0.0.0"
    got = ok(fleet.scan("d2", 0, {"heron/libz": "2.0.0"}), 200).json()["deployment"]
    assert got["packages"][0]["version"] == "2.0.0"
    rows = fleet.all_exposures()
    assert [(r["deployment_id"], r["version"]) for r in rows] == [("d1", "1.0.0.0")]
    error(fleet.scan("d3", 0, {"heron/libz": "2.1"}), 409, "unknown_release")
    error(fleet.release("libz", "2.0.0.0", 0, "heron"), 409, "already_released")


def test_versions_are_kept_as_written(fleet):
    ok(fleet.release("libz", "1.0", 0, "heron"), 201)
    ok(fleet.release("libz", "2.0", 0, "heron"), 201)
    ranges = [{"introduced": "1.0.0", "fixed": "2.0.0.0"}]
    adv = ok(fleet.advisory("A1", ecosystem="heron", ranges=ranges), 201).json()["advisory"]
    assert adv["ranges"] == ranges
    assert fleet.advisory_record("A1")["ranges"] == ranges
    ok(fleet.scan("d1", 0, {"heron/libz": "0!1.0.0"}), 200)
    assert fleet.deployment("d1")["packages"][0]["version"] == "0!1.0.0"
    assert fleet.all_exposures()[0]["version"] == "0!1.0.0"
    # a second scan in another spelling of the same version changes the shown spelling
    ok(fleet.scan("d1", 1, {"heron/libz": "1"}), 200)
    row = fleet.all_exposures()[0]
    assert row["version"] == "1" and row["opened_day"] == 0
    # a plan names the release as it was released (d1's windows are days 0 and 3)
    plan = ok(fleet.plan(3, 5), 201).json()["plan"]["upgrades"]
    assert plan == [{"deployment_id": "d1", "ecosystem": "heron", "package": "libz",
                     "version": "2.0"}]
    # a release is kept as released, in the answer to a yank too
    got = ok(fleet.yank("libz", "2", 3, "heron"), 200).json()
    assert got == {"yank": {"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 3}}


def test_an_equal_version_is_not_an_upgrade(fleet):
    ok(fleet.release("libz", "1.0", 0, "heron"), 201)
    ok(fleet.release("libz", "1.1", 0, "heron"), 201)
    ok(fleet.advisory("A1", ecosystem="heron", ranges=[{"introduced": "1.0", "fixed": "1.1"}]),
       201)
    ok(fleet.scan("d1", 0, {"heron/libz": "1.0.0"}), 200)
    plan = ok(fleet.plan(0, 5), 201).json()["plan"]["upgrades"]
    assert [(u["version"]) for u in plan] == ["1.1"]
    ok(fleet.scan("d1", 1, {"heron/libz": "1.1.0.0"}), 200)       # runs 1.1 in another spelling
    assert fleet.all_exposures() == []
    assert ok(fleet.plan(7, 5), 201).json()["plan"]["upgrades"] == []


def test_plain_versions_are_equal_only_when_the_text_is(fleet):
    ok(fleet.release("libz", "1.0.0", 0), 201)
    ok(fleet.release("libz", "1.0.1", 0), 201)
    error(fleet.release("libz", "1.0.0", 0), 409, "already_released")
    error(fleet.release("libz", "01.0.0", 0), 422, "validation_failed")
