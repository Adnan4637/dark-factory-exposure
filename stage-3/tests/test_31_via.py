"""Stage 3, "Top-level packages": every exposure gains `via`.

Requirement groups:
  S3.via.reach     the top-level packages from which the exposure's package is reached by following
                   requirements between packages the deployment runs, itself included when it is
                   top-level
  S3.via.edge      a requirement is an edge whether or not it holds; one on a package the deployment
                   does not run is no edge; the release of the version it runs is the one that counts,
                   whichever way the version is spelled
  S3.via.shape     package names, in string order, no repeats; empty when no top-level reaches it
  S3.via.follow    it follows the deployment's scans; the list filters and team scoping keep it
Random graphs (cycles included) are compared with the model.
"""
from __future__ import annotations

import random

import pytest

from api import ok
from conftest import std_reset
from mirror import Mirror, compare
from model3 import tops

ROW = {"deployment_id", "advisory_id", "ecosystem", "package", "version", "opened_day", "fix_by",
       "exploited", "overdue", "via"}


def need(package, introduced=None, fixed=None) -> tuple:
    return (package, introduced, fixed)


def hit_all(m: Mirror, eco: str, packages, severity=50, tag="A"):
    """One advisory for each of `packages` that covers every version, so that each package a
    deployment runs has an exposure."""
    for i, package in enumerate(packages):
        m.advisory(f"{tag}-{package}", eco, package, [{"introduced": None, "fixed": None}],
                   severity, 0)


def via_of(f, deployment_id="d1", **params) -> dict:
    """{package: via} of the deployment's exposures (one per package here)."""
    rows = f.all_exposures(deployment_id=deployment_id, **params)
    found = {}
    for row in rows:
        assert set(row) == ROW, set(row) ^ ROW
        assert isinstance(row["via"], list)
        found.setdefault(row["package"], row["via"])
        assert found[row["package"]] == row["via"]
    return found


def world(make_fleet, requires: dict, running=None, eco="wren", version="1.0.0", severity=50):
    """Release each package of `requires` ({package: [(dep, introduced, fixed)]}) at `version`,
    an advisory for each, and d1 running `running` (default: all of them)."""
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    for package, deps in requires.items():
        m.release(eco, package, version, 0, deps)
    hit_all(m, eco, sorted(requires), severity)
    m.scan("d1", 0, {(eco, p): version for p in (running if running is not None else requires)})
    return m


# --- the cases -------------------------------------------------------------------------------

def test_a_lone_package_is_top_level_and_names_itself(make_fleet):
    m = world(make_fleet, {"libz": []})
    assert via_of(m.fleet) == {"libz": ["libz"]}


def test_a_chain_reaches_down_to_the_package_at_its_end(make_fleet):
    m = world(make_fleet, {"app": [need("mid")], "mid": [need("libz")], "libz": []})
    assert via_of(m.fleet) == {"app": ["app"], "mid": ["app"], "libz": ["app"]}
    compare(m.fleet, m.model)


def test_a_diamond_names_both_clients_in_string_order(make_fleet):
    m = world(make_fleet, {"worker": [need("libz")], "api": [need("libz")], "libz": []})
    assert via_of(m.fleet) == {"api": ["api"], "worker": ["worker"], "libz": ["api", "worker"]}


def test_names_are_sorted_character_by_character(make_fleet):
    names = ["lib-x", "lib0", "lib9", "liba", "libb", "lib-a", "a", "a-b", "a0", "z"]
    m = world(make_fleet, {**{n: [need("base")] for n in names}, "base": []})
    got = via_of(m.fleet)["base"]
    assert got == sorted(names)
    assert got == ["a", "a-b", "a0", "lib-a", "lib-x", "lib0", "lib9", "liba", "libb", "z"]


def test_a_top_level_package_that_something_else_does_not_require_stays_top_level(make_fleet):
    m = world(make_fleet, {"app": [need("libz")], "libz": [], "tool": []})
    assert via_of(m.fleet) == {"app": ["app"], "libz": ["app"], "tool": ["tool"]}


def test_a_requirement_is_an_edge_whether_or_not_it_holds(make_fleet):
    m = world(make_fleet, {"app": [need("libz", "2.0.0", "3.0.0")], "libz": []})
    # libz 1.0.0 is outside [2.0.0, 3.0.0): the requirement does not hold, yet libz is not top-level
    assert via_of(m.fleet) == {"app": ["app"], "libz": ["app"]}


def test_a_requirement_on_a_package_that_is_not_run_is_no_edge(make_fleet):
    m = world(make_fleet, {"app": [need("ghost"), need("libz")], "libz": []})
    assert via_of(m.fleet) == {"app": ["app"], "libz": ["app"]}
    m = world(make_fleet, {"app": [need("ghost")], "libz": [], "ghost": []}, running=["app", "libz"])
    assert via_of(m.fleet) == {"app": ["app"], "libz": ["libz"]}


def test_a_cycle_has_no_top_level_package(make_fleet):
    m = world(make_fleet, {"a": [need("b")], "b": [need("a")]})
    assert via_of(m.fleet) == {"a": [], "b": []}
    compare(m.fleet, m.model)


def test_a_cycle_below_a_top_level_package_is_reached_from_it(make_fleet):
    m = world(make_fleet, {"top": [need("a")], "a": [need("b")], "b": [need("a")]})
    assert via_of(m.fleet) == {"top": ["top"], "a": ["top"], "b": ["top"]}


def test_a_cycle_of_three_and_a_tail(make_fleet):
    m = world(make_fleet, {"a": [need("b")], "b": [need("c")], "c": [need("a"), need("tail")],
                           "tail": []})
    assert via_of(m.fleet) == {"a": [], "b": [], "c": [], "tail": []}


def test_a_top_level_package_in_a_cycle_does_not_exist_but_one_outside_it_does(make_fleet):
    m = world(make_fleet, {"x": [need("a")], "y": [need("b")], "a": [need("b")],
                           "b": [need("a")]})
    assert via_of(m.fleet) == {"x": ["x"], "y": ["y"], "a": ["x", "y"], "b": ["x", "y"]}


def test_a_deployment_that_runs_only_the_required_package_makes_it_top_level(make_fleet):
    m = world(make_fleet, {"app": [need("libz")], "libz": []}, running=["libz"])
    assert via_of(m.fleet) == {"libz": ["libz"]}


def test_the_release_of_the_running_version_decides(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "app", "2.0.0", 0, [])
    m.release("wren", "app", "3.0.0", 0, [need("libq")])
    for p in ("libz", "libq"):
        m.release("wren", p, "1.0.0", 0)
        m.advisory(f"A-{p}", "wren", p, [{"introduced": None, "fixed": None}], 50, 0)
    base = {("wren", "libz"): "1.0.0", ("wren", "libq"): "1.0.0"}
    m.scan("d1", 0, {**base, ("wren", "app"): "1.0.0"})
    assert via_of(m.fleet) == {"libz": ["app"], "libq": ["libq"]}
    m.scan("d1", 1, {**base, ("wren", "app"): "2.0.0"})
    assert via_of(m.fleet) == {"libz": ["libz"], "libq": ["libq"]}
    m.scan("d1", 2, {**base, ("wren", "app"): "3.0.0"})
    assert via_of(m.fleet) == {"libz": ["libz"], "libq": ["app"]}
    m.scan("d1", 3, base)
    assert via_of(m.fleet) == {"libz": ["libz"], "libq": ["libq"]}
    compare(m.fleet, m.model)


def test_the_release_is_found_whichever_way_the_running_version_is_spelled(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("heron", "app", "1.0", 0, [need("libz")])
    m.release("heron", "libz", "1.0", 0)
    m.advisory("A1", "heron", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    for spelling in ("1.0", "1", "1.0.0", "0!1.0", "1.0.0.0.0", "0!1"):
        m.scan("d1", 0, {("heron", "app"): spelling, ("heron", "libz"): "1.0"})
        assert via_of(m.fleet) == {"libz": ["app"]}, spelling
    m.release("crane", "app", "1.0-1", 0, [need("libz")])
    m.release("crane", "libz", "1.0", 0)
    m.advisory("A2", "crane", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    for spelling in ("1.0-1", "1.0-01", "0:1.0-1", "1.00-1"):
        m.scan("d1", 0, {("crane", "app"): spelling, ("crane", "libz"): "1.0"})
        got = [r["via"] for r in m.fleet.all_exposures(ecosystem="crane")]
        assert got == [["app"]], spelling
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "libz", "1.0.0", 0)
    m.advisory("A3", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    for spelling in ("1.0.0", "1.0.0+b1", "1.0.0+zz"):
        m.scan("d1", 0, {("wren", "app"): spelling, ("wren", "libz"): "1.0.0"})
        got = [r["via"] for r in m.fleet.all_exposures(ecosystem="wren")]
        assert got == [["app"]], spelling


def test_requirements_stay_inside_the_ecosystem(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    for eco in ("wren", "crane", "heron"):
        m.release(eco, "libz", "1.0" if eco == "heron" else "1.0.0" if eco == "wren" else "1.0-1",
                  0)
        m.advisory(f"A-{eco}", eco, "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0",
                     ("crane", "libz"): "1.0-1", ("heron", "libz"): "1.0"})
    rows = {r["ecosystem"]: r["via"] for r in m.fleet.all_exposures() if r["package"] == "libz"}
    assert rows == {"wren": ["app"], "crane": ["libz"], "heron": ["libz"]}
    # the wren app does not bring in a crane or heron libz even when only those run
    m.scan("d1", 1, {("wren", "app"): "1.0.0", ("crane", "libz"): "1.0-1"})
    rows = {r["ecosystem"]: r["via"] for r in m.fleet.all_exposures() if r["package"] == "libz"}
    assert rows == {"crane": ["libz"]}


def test_the_same_package_name_in_two_ecosystems_is_not_one_package(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "libz", "1.0.0", 0)
    m.release("crane", "libz", "1.0-1", 0)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("crane", "app", "1.0-1", 0)
    for eco in ("wren", "crane"):
        m.advisory(f"A-{eco}", eco, "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0",
                     ("crane", "app"): "1.0-1", ("crane", "libz"): "1.0-1"})
    rows = {r["ecosystem"]: r["via"] for r in m.fleet.all_exposures()}
    assert rows == {"wren": ["app"], "crane": ["libz"]}


def test_ten_requirements_and_a_wide_top(make_fleet):
    deps = {f"dep{i}": [] for i in range(10)}
    m = world(make_fleet, {"app": [need(d) for d in deps], **deps})
    got = via_of(m.fleet)
    assert all(got[d] == ["app"] for d in deps) and got["app"] == ["app"]
    wide = {f"top{i:02}": [need("base")] for i in range(25)}
    m = world(make_fleet, {**wide, "base": []})
    assert via_of(m.fleet)["base"] == sorted(wide)


# --- it follows the fleet --------------------------------------------------------------------

def test_every_exposure_row_carries_via_and_the_list_filters_keep_it(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "libz", "1.0.0", 0)
    m.release("crane", "libz", "1.0-1", 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.advisory("A2", "wren", "libz", [{"introduced": "1.0.0", "fixed": "2.0.0"}], 80, 0)
    m.advisory("A3", "crane", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    for d in ("d1", "d2", "d3"):
        m.scan(d, 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0",
                      ("crane", "libz"): "1.0-1"})
    f = m.fleet
    every = f.all_exposures()
    assert len(every) == 9 and all(set(r) == ROW for r in every)
    assert {(r["ecosystem"], r["via"] == ["app"]) for r in every if r["package"] == "libz"} == \
        {("wren", True), ("crane", False)}
    for r in f.all_exposures(ecosystem="crane"):
        assert r["via"] == ["libz"]
    for r in f.all_exposures(ecosystem="wren"):
        assert r["via"] == ["app"]
    for d in ("d1", "d2", "d3"):
        assert [r["via"] for r in f.all_exposures(deployment_id=d)] == \
            [r["via"] for r in every if r["deployment_id"] == d]
    mine = ok(f.exposures(f.t1)).json()["exposures"]
    assert mine and all(set(r) == ROW and r["via"] in (["app"], ["libz"]) for r in mine)
    page = ok(f.exposures(limit=2)).json()
    assert [set(r) for r in page["exposures"]] == [ROW, ROW]
    compare(f, m.model)


def test_via_follows_each_scan_of_the_deployment_only(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "app", "1.0.0", 0, [need("libz")])
    m.release("wren", "libz", "1.0.0", 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    m.scan("d2", 0, {("wren", "libz"): "1.0.0"})
    f = m.fleet
    assert via_of(f, "d1") == {"libz": ["app"]} and via_of(f, "d2") == {"libz": ["libz"]}
    m.scan("d2", 1, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    assert via_of(f, "d1") == {"libz": ["app"]} and via_of(f, "d2") == {"libz": ["app"]}
    m.scan("d1", 2, {("wren", "libz"): "1.0.0"})
    assert via_of(f, "d1") == {"libz": ["libz"]} and via_of(f, "d2") == {"libz": ["app"]}
    compare(f, m.model)


def test_an_exposure_that_stays_open_follows_a_new_via(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    for v in ("1.0.0", "1.1.0"):
        m.release("wren", "app", v, 0, [need("libz")] if v == "1.0.0" else [need("libq")])
    for p in ("libz", "libq"):
        m.release("wren", p, "1.0.0", 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    first = m.fleet.all_exposures()[0]
    assert first["via"] == ["app"]
    m.scan("d1", 3, {("wren", "app"): "1.1.0", ("wren", "libq"): "1.0.0", ("wren", "libz"): "1.0.0"})
    again = m.fleet.all_exposures()[0]
    assert again["via"] == ["libz"] and again["opened_day"] == first["opened_day"] == 0


def test_a_new_release_of_a_requiring_package_changes_nothing_until_it_runs(make_fleet):
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    m.release("wren", "app", "1.0.0", 0, [])
    m.release("wren", "libz", "1.0.0", 0)
    m.advisory("A1", "wren", "libz", [{"introduced": None, "fixed": None}], 50, 0)
    m.scan("d1", 0, {("wren", "app"): "1.0.0", ("wren", "libz"): "1.0.0"})
    m.release("wren", "app", "2.0.0", 1, [need("libz")])
    assert via_of(m.fleet) == {"libz": ["libz"]}
    m.scan("d1", 2, {("wren", "app"): "2.0.0", ("wren", "libz"): "1.0.0"})
    assert via_of(m.fleet) == {"libz": ["app"]}


@pytest.mark.restarts
def test_via_survives_a_kill(make_fleet, restart):
    m = world(make_fleet, {"app": [need("mid")], "mid": [need("libz")], "libz": [], "x": [],
                           "a": [need("b")], "b": [need("a")]})
    before = m.fleet.all_exposures()
    assert any(r["via"] == [] for r in before)
    restart()
    assert m.fleet.all_exposures() == before
    compare(m.fleet, m.model)


# --- random graphs ---------------------------------------------------------------------------

def graph(rng: random.Random, n: int, cyclic: bool) -> dict:
    names = [f"p{i:02}" for i in range(n)]
    rng.shuffle(names)
    out = {}
    for i, name in enumerate(names):
        pool = names if cyclic else names[:i]
        pool = [p for p in pool if p != name]
        out[name] = sorted(rng.sample(pool, min(len(pool), rng.choice((0, 0, 1, 1, 2, 3)))))
    return out


@pytest.mark.parametrize("seed", range(12))
def test_random_graphs_match_the_model(make_fleet, seed):
    rng = random.Random(f"via:{seed}")
    eco = rng.choice(("wren", "heron", "crane"))
    one = {"wren": "1.0.0", "heron": "1.0", "crane": "1.0-1"}[eco]
    two = {"wren": "2.0.0", "heron": "2.0", "crane": "2.0-1"}[eco]
    body = std_reset()
    m = Mirror(make_fleet(body), body)
    cyclic = seed % 2 == 1
    g = graph(rng, rng.randint(4, 18), cyclic)
    for name, deps in sorted(g.items()):
        m.release(eco, name, one, 0, [need(d, rng.choice((None, one)), rng.choice((None, two)))
                                      for d in deps])
        m.release(eco, name, two, 0, [need(d) for d in rng.sample(deps, len(deps) // 2)])
        m.advisory(f"A-{name}", eco, name, [{"introduced": None, "fixed": None}], 50, 0)
    def some():
        running = {(eco, p): rng.choice((one, two)) for p in g if rng.random() < 0.75}
        return running or {(eco, sorted(g)[0]): one}

    for d in ("d1", "d2", "d3"):
        m.scan(d, 0, some())
    compare(m.fleet, m.model)
    for day in range(1, 4):                 # and as the fleet changes
        d = rng.choice(("d1", "d2", "d3"))
        m.scan(d, day, some())
        compare(m.fleet, m.model)
    for row in m.fleet.all_exposures():
        assert row["via"] == sorted(set(row["via"]))


def test_the_model_agrees_with_a_hand_worked_graph():
    needs = {"app": ["mid", "lib"], "mid": ["lib"], "lib": ["base"], "base": [], "solo": [],
             "c1": ["c2"], "c2": ["c1"]}
    running = {("w", k): "1" for k in needs}
    got = tops(running, lambda key, _: [(("w", d), None) for d in needs[key[1]]])
    assert got == {("w", "app"): ["app"], ("w", "mid"): ["app"], ("w", "lib"): ["app"],
                   ("w", "base"): ["app"], ("w", "solo"): ["solo"], ("w", "c1"): [],
                   ("w", "c2"): []}
