"""Spec sections 3, 4, 6, 7, 8, 10: what a body may hold. Every refusal here is 422
validation_failed, and changes nothing (the highest day does not rise, nothing is stored).

Requirement groups:
  R3.versions   MAJOR.MINOR.PATCH, <= 9 digits, no leading zero, numeric comparison
  R3.names      package names and ids patterns
  R4.unknown    an unnamed field in a body or in an object inside it
  R4.types      missing field, wrong type, value out of range
  R7.ranges     1 to 10 ranges, introduced older than fixed
"""
from __future__ import annotations

import pytest

from api import error, ok

BAD_VERSIONS = [
    "1", "1.0", "1.0.0.0", "01.0.0", "1.00.0", "1.0.00", "1.0.0-rc1", "v1.0.0", "1.0.0 ",
    " 1.0.0", "1.0.0\n", "\n1.0.0", "1.0.-1", "+1.0.0", "1.0.0+b", "1.a.0", "", "1..0", "1.0.",
    ".1.0", "1234567890.0.0", "1.1234567890.0", "1.0.1234567890", "\u0661.0.0", "1.0.0\u0660",
    "1,0,0", "1.0.0\x00", "0x1.0.0", "1.0.0e1", "1_0.0.0", "１.0.0",
]
GOOD_VERSIONS = ["0.0.0", "0.0.1", "1.10.0", "10.0.0", "999999999.999999999.999999999",
                 "100000000.0.0", "1.2.3"]
BAD_NAMES = ["", "Libz", "LIBZ", "-libz", "lib_z", "lib.z", "lib z", "a" * 65, "libz\n", "\u00e9",
             "libz/", "lib+z", " libz", "libz ", "\u0661lib"]
GOOD_NAMES = ["0", "a", "a" * 64, "a-b-c", "0-0", "9lives", "z-"]
BAD_IDS = ["", "a b", "a" * 65, "a/b", "a\n", "\u00e9", "a#", "a,b", "a@b", "a\\b", "a*"]
GOOD_IDS = ["A", "a_b.c:d-e", "x" * 64, "0", "-", "a.", ":", "_"]
NOT_INTS = ["1", 1.5, True, False, None, [], {}, "x"]
NOT_DAYS = [-1, *NOT_INTS]


def day_not_risen(fleet, want=0):
    assert fleet.summary()["day"] == want


# --- versions -------------------------------------------------------------------------------

@pytest.mark.parametrize("version", BAD_VERSIONS)
def test_release_with_a_bad_version_is_422(fleet, version):
    error(fleet.release("libz", version, 7), 422, "validation_failed")
    day_not_risen(fleet)


@pytest.mark.parametrize("version", GOOD_VERSIONS)
def test_release_with_a_good_version_is_201(fleet, version):
    resp = ok(fleet.release("libz", version, 0), 201).json()
    assert resp["release"] == {"package": "libz", "version": version, "day": 0}


@pytest.mark.parametrize("version", [1, 1.5, None, True, ["1.0.0"], {"v": "1.0.0"}])
def test_a_version_that_is_not_text_is_422(fleet, version):
    resp = fleet.post(fleet.feed, "/releases", {"package": "libz", "version": version, "day": 0})
    error(resp, 422, "validation_failed")


def test_versions_compare_as_numbers_in_ranges(fleet):
    for v in ("1.9.0", "1.10.0", "1.2.9", "1.2.10", "9.0.0", "10.0.0", "99999999.0.0",
              "100000000.0.0"):
        ok(fleet.release("libz", v, 0), 201)
    ok(fleet.advisory("A1", ranges=[{"introduced": "1.9.0", "fixed": "1.10.0"}]), 201)
    ok(fleet.advisory("A2", ranges=[{"introduced": "1.2.9", "fixed": "1.2.10"}]), 201)
    ok(fleet.advisory("A3", ranges=[{"introduced": "9.0.0", "fixed": "10.0.0"}]), 201)
    ok(fleet.advisory("A4", ranges=[{"introduced": "99999999.0.0", "fixed": "100000000.0.0"}]),
       201)
    runs = {"d1": "1.9.0", "d2": "1.2.10", "d3": "99999999.0.0"}
    for d, v in runs.items():
        ok(fleet.scan(d, 0, {"libz": v}), 200)
    got = {(r["deployment_id"], r["advisory_id"]) for r in fleet.all_exposures()}
    assert got == {("d1", "A1"), ("d3", "A4")}
    ok(fleet.scan("d2", 0, {"libz": "9.0.0"}), 200)
    ok(fleet.scan("d1", 0, {"libz": "1.10.0"}), 200)
    got = {(r["deployment_id"], r["advisory_id"]) for r in fleet.all_exposures()}
    assert got == {("d2", "A3"), ("d3", "A4")}


# --- names and ids --------------------------------------------------------------------------

@pytest.mark.parametrize("name", BAD_NAMES)
def test_bad_package_name_is_422_everywhere(fleet, name):
    error(fleet.release(name, "1.0.0", 0), 422, "validation_failed")
    error(fleet.advisory("A1", package=name), 422, "validation_failed")
    error(fleet.scan("d1", 0, [{"package": name, "version": "1.0.0"}]), 422, "validation_failed")


@pytest.mark.parametrize("name", GOOD_NAMES)
def test_good_package_name_works(fleet, name):
    ok(fleet.release(name, "1.0.0", 0), 201)
    ok(fleet.advisory("A1", package=name), 201)
    ok(fleet.scan("d1", 0, {name: "1.0.0"}), 200)
    assert [r["package"] for r in fleet.all_exposures()] == [name]


@pytest.mark.parametrize("ident", BAD_IDS)
def test_bad_advisory_id_is_422(fleet, ident):
    error(fleet.advisory(ident), 422, "validation_failed")
    day_not_risen(fleet)


@pytest.mark.parametrize("ident", GOOD_IDS)
def test_good_advisory_id_is_201(fleet, ident):
    fleet.release("libz", "1.0.0", 0)
    ok(fleet.advisory(ident), 201)
    assert fleet.advisory_record(ident)["advisory_id"] == ident


@pytest.mark.parametrize("value", [1, None, ["A"], True])
def test_ids_must_be_text(fleet, value):
    error(fleet.advisory(value), 422, "validation_failed")


# --- days and integers ----------------------------------------------------------------------

@pytest.mark.parametrize("day", NOT_DAYS)
def test_a_bad_day_is_422_on_every_state_changing_request(fleet, day):
    fleet.libz()
    ok(fleet.advisory("A0", day=0), 201)
    for resp in (
            fleet.release("libz", "1.3.0", day),
            fleet.advisory("A1", day=day),
            fleet.exploit("A0", day),
            fleet.scan("d1", day, {"libz": "1.0.0"}),
            fleet.change("d1", day, criticality=2),
            fleet.plan(day, 1),
            fleet.token("zzz", day=day, role="feed")):
        error(resp, 422, "validation_failed")
    day_not_risen(fleet)


def test_a_missing_day_is_422_everywhere(fleet):
    fleet.libz()
    ok(fleet.advisory("A0", day=0), 201)
    bodies = [
        (fleet.feed, "/releases", {"package": "libz", "version": "1.3.0"}),
        (fleet.feed, "/advisories", {"advisory_id": "A1", "package": "libz",
                                     "ranges": [{"introduced": None, "fixed": None}],
                                     "severity": 5, "likelihood": 5}),
        (fleet.feed, "/advisories/A0/exploited", {}),
        (fleet.scanner, "/deployments/d1/scans", {"packages": []}),
        (fleet.ops, "/deployments/d1/changes", {"criticality": 2}),
        (fleet.ops, "/plans", {"slots": 1}),
        (fleet.ops, "/tokens", {"role": "feed", "token": "n"}),
    ]
    for token, path, body in bodies:
        error(fleet.post(token, path, body), 422, "validation_failed")


# --- unnamed fields and malformed bodies ------------------------------------------------------

def test_an_unnamed_field_is_422_on_every_body(fleet):
    fleet.libz()
    ok(fleet.advisory("A0", day=0), 201)
    base = [
        (fleet.feed, "/releases", {"package": "libz", "version": "1.3.0", "day": 0}),
        (fleet.feed, "/advisories", {"advisory_id": "A1", "package": "libz",
                                     "ranges": [{"introduced": None, "fixed": None}],
                                     "severity": 5, "likelihood": 5, "day": 0}),
        (fleet.feed, "/advisories/A0/exploited", {"day": 0}),
        (fleet.scanner, "/deployments/d1/scans", {"day": 0, "packages": []}),
        (fleet.ops, "/deployments/d1/changes", {"day": 0, "criticality": 2}),
        (fleet.ops, "/plans", {"day": 0, "slots": 1}),
        (fleet.ops, "/tokens", {"role": "feed", "token": "n", "day": 0}),
    ]
    for token, path, body in base:
        error(fleet.post(token, path, {**body, "surprise": 1}), 422, "validation_failed")
    error(fleet.post(fleet.feed, "/advisories", {**base[1][2], "ranges": [
        {"introduced": None, "fixed": None, "surprise": 1}]}), 422, "validation_failed")
    error(fleet.post(fleet.scanner, "/deployments/d1/scans", {"day": 0, "packages": [
        {"package": "libz", "version": "1.0.0", "surprise": 1}]}), 422, "validation_failed")
    day_not_risen(fleet)


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b"null", b'"x"', b"12", b"true",
                                 b'{"day": 0,}', b"\xff\xfe", b'{"day": 0} {"day": 1}'])
def test_malformed_bodies_are_422(fleet, raw):
    fleet.libz(("1.0.0",))
    ok(fleet.advisory("A1"), 201)
    for token, path in ((fleet.feed, "/releases"), (fleet.ops, "/plans"),
                        (fleet.scanner, "/deployments/d1/scans"),
                        (fleet.ops, "/deployments/d1/changes"), (fleet.ops, "/tokens"),
                        (fleet.feed, "/advisories"), (fleet.feed, "/advisories/A1/exploited")):
        error(fleet.api.call("POST", path, raw=raw, token=token), 422, "validation_failed")
    day_not_risen(fleet)


def test_a_missing_field_is_422_on_release_and_advisory(fleet):
    for body in ({"version": "1.0.0", "day": 0}, {"package": "libz", "day": 0},
                 {"package": "libz", "version": "1.0.0"}):
        error(fleet.post(fleet.feed, "/releases", body), 422, "validation_failed")
    full = {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None}], "severity": 5, "likelihood": 5,
            "day": 0}
    for missing in full:
        body = {k: v for k, v in full.items() if k != missing}
        error(fleet.post(fleet.feed, "/advisories", body), 422, "validation_failed")


# --- advisories -----------------------------------------------------------------------------

@pytest.mark.parametrize("severity", [-1, 101, 1000, "50", 50.5, True, None, [50]])
def test_bad_severity_is_422(fleet, severity):
    error(fleet.advisory("A1", severity=severity), 422, "validation_failed")


@pytest.mark.parametrize("likelihood", [-1, 1001, 100000, "5", 5.5, True, None])
def test_bad_likelihood_is_422(fleet, likelihood):
    error(fleet.advisory("A1", likelihood=likelihood), 422, "validation_failed")


@pytest.mark.parametrize("severity,likelihood", [(0, 0), (100, 1000), (0, 1000), (100, 0)])
def test_severity_and_likelihood_bounds_are_inclusive(fleet, severity, likelihood):
    resp = ok(fleet.advisory("A1", severity=severity, likelihood=likelihood), 201).json()
    assert resp["advisory"]["severity"] == severity
    assert resp["advisory"]["likelihood"] == likelihood


BAD_RANGES = [
    [], "x", {}, None, [None], ["1.0.0"], [[]],
    [{"introduced": "1.0.0"}], [{"fixed": "1.0.0"}], [{}],
    [{"introduced": "1.0.0", "fixed": "1.0.0"}],
    [{"introduced": "2.0.0", "fixed": "1.0.0"}],
    [{"introduced": "1.10.0", "fixed": "1.9.0"}],
    [{"introduced": "bad", "fixed": None}],
    [{"introduced": None, "fixed": "1.0"}],
    [{"introduced": 1, "fixed": None}],
    [{"introduced": None, "fixed": True}],
    [{"introduced": "1.0.0", "fixed": "2.0.0"}, {"introduced": "3.0.0", "fixed": "2.0.0"}],
    [{"introduced": None, "fixed": None}] * 11,
]


@pytest.mark.parametrize("ranges", BAD_RANGES, ids=[str(i) for i in range(len(BAD_RANGES))])
def test_bad_ranges_are_422(fleet, ranges):
    body = {"advisory_id": "A1", "package": "libz", "ranges": ranges, "severity": 5,
            "likelihood": 5, "day": 0}
    error(fleet.post(fleet.feed, "/advisories", body), 422, "validation_failed")
    day_not_risen(fleet)
    ok(fleet.advisory("A1", ranges=[{"introduced": None, "fixed": None}]), 201)   # id unused


def test_ten_ranges_and_open_ended_ranges_are_accepted(fleet):
    ranges = [{"introduced": f"{i}.0.0", "fixed": f"{i}.5.0"} for i in range(10)]
    got = ok(fleet.advisory("A1", ranges=ranges), 201).json()["advisory"]["ranges"]
    assert got == ranges
    for n, r in enumerate(({"introduced": None, "fixed": None},
                           {"introduced": None, "fixed": "1.0.0"},
                           {"introduced": "1.0.0", "fixed": None},
                           {"introduced": "0.0.0", "fixed": "0.0.1"})):
        resp = ok(fleet.advisory(f"B{n}", ranges=[r]), 201).json()["advisory"]
        assert resp["ranges"] == [r]


def test_advisory_may_name_a_package_with_no_release(fleet):
    resp = ok(fleet.advisory("A1", package="ghost"), 201).json()
    assert resp["advisory"]["package"] == "ghost"


# --- scans ----------------------------------------------------------------------------------

def test_scan_validation(fleet):
    fleet.libz()
    row = {"package": "libz", "version": "1.0.0"}
    bad = [
        "x", None, {}, [None], [{"package": "libz"}], [{"version": "1.0.0"}],
        [row, row], [row, {"package": "libz", "version": "1.1.0"}],
        [{"package": "libz", "version": "1.0"}], [{"package": "Libz", "version": "1.0.0"}],
        [{"package": "libz", "version": 1}], [["libz", "1.0.0"]],
        # a body error comes before an unknown release
        [{"package": "libz", "version": "9.9.9"}, {"package": "libz", "version": "9.9.9"}],
    ]
    for packages in bad:
        error(fleet.post(fleet.scanner, "/deployments/d1/scans", {"day": 0, "packages": packages}),
              422, "validation_failed")
    assert fleet.deployment("d1")["last_scan_day"] is None


def test_scan_of_an_unreleased_version_or_package_is_409_and_changes_nothing(fleet):
    fleet.libz()
    ok(fleet.scan("d1", 3, {"libz": "1.0.0"}), 200)
    error(fleet.scan("d1", 4, {"libz": "1.0.0", "ghost": "1.0.0"}), 409, "unknown_release")
    error(fleet.scan("d1", 4, {"libz": "9.9.9"}), 409, "unknown_release")
    error(fleet.scan("d1", 4, {"libz": "1.0.1"}), 409, "unknown_release")
    d1 = fleet.deployment("d1")
    assert d1["packages"] == [{"package": "libz", "version": "1.0.0"}]
    assert d1["last_scan_day"] == 3
    assert fleet.summary()["day"] == 3


# --- changes --------------------------------------------------------------------------------

@pytest.mark.parametrize("fields", [
    {}, {"criticality": 0}, {"criticality": 6}, {"criticality": "3"}, {"criticality": True},
    {"criticality": None}, {"criticality": 2.5}, {"windows": []}, {"windows": [0, 0]},
    {"windows": [7]}, {"windows": [-1]}, {"windows": ["1"]}, {"windows": [True]},
    {"windows": 3}, {"windows": None}, {"windows": [1.5]},
    {"criticality": 3, "windows": []}, {"criticality": 9, "windows": [1]},
    {"deployment_id": "d1", "criticality": 2}, {"team_id": "t2", "criticality": 2},
    {"packages": [], "criticality": 2},
])
def test_bad_change_is_422_and_changes_nothing(fleet, fields):
    error(fleet.post(fleet.ops, "/deployments/d1/changes", {"day": 5, **fields}), 422,
          "validation_failed")
    d1 = fleet.deployment("d1")
    assert (d1["criticality"], d1["windows"]) == (3, [0, 3])
    day_not_risen(fleet)


@pytest.mark.parametrize("fields", [{"criticality": 5}, {"windows": [2, 6]},
                                    {"criticality": 1, "windows": [0, 1, 2, 3, 4, 5, 6]},
                                    {"windows": [4]}])
def test_good_change_is_200(fleet, fields):
    got = ok(fleet.change("d1", 5, **fields), 200).json()["deployment"]
    for k, v in fields.items():
        assert got[k] == v
    assert got["deployment_id"] == "d1" and got["team_id"] == "t1"


# --- plans ----------------------------------------------------------------------------------

@pytest.mark.parametrize("slots", [-1, 1001, 10 ** 6, "5", 5.5, True, None, [5]])
def test_bad_slots_is_422(fleet, slots):
    error(fleet.post(fleet.ops, "/plans", {"day": 0, "slots": slots}), 422, "validation_failed")
    day_not_risen(fleet)
    ok(fleet.plan(0, 1), 201)      # no plan was recorded for day 0


@pytest.mark.parametrize("slots", [0, 1, 1000])
def test_slots_bounds_are_inclusive(fleet, slots):
    plan = ok(fleet.plan(0, slots), 201).json()["plan"]
    assert plan == {"day": 0, "slots": slots, "upgrades": []}


# --- tokens ---------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    {"token": "n", "day": 0},                                  # neither role nor team_id
    {"role": "feed", "team_id": "t1", "token": "n", "day": 0},  # both
    {"role": "ops", "token": "n", "day": 0},
    {"role": "team", "token": "n", "day": 0},
    {"role": "Feed", "token": "n", "day": 0},
    {"role": "", "token": "n", "day": 0},
    {"role": None, "token": "n", "day": 0},
    {"role": ["feed"], "token": "n", "day": 0},
    {"team_id": 7, "token": "n", "day": 0},
    {"team_id": None, "token": "n", "day": 0},
    {"role": "feed", "day": 0},                                # no token
    {"role": "feed", "token": "", "day": 0},
    {"role": "feed", "token": 5, "day": 0},
    {"role": "feed", "token": None, "day": 0},
    {"role": "feed", "token": "n", "day": 0, "scanner": True},
    {"feed": True, "token": "n", "day": 0},
    {"role": "feed", "feed": True, "token": "n", "day": 0},
])
def test_bad_token_body_is_422(fleet, body):
    error(fleet.post(fleet.ops, "/tokens", body), 422, "validation_failed")
    assert fleet.summary()["day"] == 0
    ok(fleet.release("libz", "1.0.0", 0), 201)      # the feed's own token still works


# --- exposures query ------------------------------------------------------------------------

@pytest.mark.parametrize("params", [
    {"limit": 0}, {"limit": 501}, {"limit": -1}, {"limit": "abc"}, {"limit": ""},
    {"limit": "1.5"}, {"limit": "1e2"}, {"limit": "5000"},
    {"after": "d1"}, {"after": ""}, {"after": "/A1"}, {"after": "d1/"}, {"after": "d1/A1/x"},
    {"after": "d 1/A1"}, {"after": "d1/A 1"}, {"after": "d1//A1"}, {"after": "/"},
])
def test_bad_exposure_query_is_422(fleet, params):
    error(fleet.exposures(**params), 422, "validation_failed")
    error(fleet.exposures(fleet.t1, **params), 422, "validation_failed")


@pytest.mark.parametrize("params", [{"limit": 1}, {"limit": 500}, {"limit": 100},
                                    {"after": "d1/A1"}, {"after": "zzz/ZZZ"},
                                    {"deployment_id": "d1"}, {"after": "d9/A:1"}])
def test_good_exposure_query_is_200(fleet, params):
    body = ok(fleet.exposures(**params)).json()
    assert body["has_more"] is False and body["exposures"] == []
