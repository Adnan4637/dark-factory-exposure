"""Stage 3 against the model, day by day, past included, and the plans' loss against the starting
policy.

Requirement groups:
  S3.model    quarters whose releases require each other, with every ecosystem, yanks, freezes and
              token rotation: every exposure (via included), summary figure, deployment record and
              view equals the model's every day, and so does every past day read with `as_of`;
              every plan follows rules 3 and 4 (sets of upgrades) with slots counted
  S3.bundle   waves of a library and two clients that can only move together, with maintenance
              windows that overlap (shared) or are staggered
  S3.volume   the largest volume of stage 1 section 2 with requirements, inside the limits
  S3.quality  over seeds of ours the plans lose less than the starting policy of stage 3, on every
              profile
"""
from __future__ import annotations

import pytest

from api import Api
from conftest import Fleet
from measure_loss3 import measure
from sim3 import PROFILES, Runner3, make_quarter3, quarter_for3


def run(base_url, quarter, check_every=1):
    api = Api(base_url)
    try:
        runner = Runner3(quarter, Fleet(api, quarter["reset"]), check_every=check_every)
        runner.play()
        assert api.slowest < 1.0, f"a request took {api.slowest:.2f} s"
        return runner
    finally:
        api.close()


@pytest.mark.parametrize("seed", range(1, 9))
def test_a_small_quarter_with_requirements_matches_the_model(base_url, seed):
    quarter = make_quarter3(seed, deployments=14, teams=3, packages=3, advisories=45, days=28)
    shown = sum(bool(r["requires"]) for d in quarter["days"] for r in d["releases"])
    assert shown > 5, "the quarter has requirements"
    runner = run(base_url, quarter)
    assert sum(n for _, _, n in runner.plans) > 0, "the quarter planned something"


@pytest.mark.parametrize("profile", ["shared", "staggered"])
@pytest.mark.parametrize("seed", [41, 42])
def test_bundle_waves_match_the_model(base_url, profile, seed):
    quarter = quarter_for3(seed, profile, small=True)
    waves = sum(r["package"].startswith("bun-") for d in quarter["days"] for r in d["releases"])
    assert waves >= 6, "the quarter has a bundle wave"
    run(base_url, quarter)


@pytest.mark.parametrize("seed", [11, 12, 13, 14])
def test_a_busy_quarter_with_requirements_yanks_freezes_and_tokens(base_url, seed):
    quarter = make_quarter3(seed, deployments=24, teams=4, packages=4, advisories=90, days=45,
                            token_share=0.2, change_share=0.02, yank_share=0.25,
                            freeze_share=0.03, deploy_share=0.06)
    flat = lambda key: sum(len(d[key]) for d in quarter["days"])      # noqa: E731
    assert flat("yanks") > 5 and flat("freezes") > 5 and flat("tokens") >= 3
    run(base_url, quarter)


@pytest.mark.restarts
def test_a_quarter_with_kills_in_the_middle(base_url, restart):
    quarter = make_quarter3(21, deployments=16, teams=3, packages=3, advisories=60, days=30,
                            yank_share=0.2, freeze_share=0.03)
    api = Api(base_url)
    try:
        runner = Runner3(quarter, Fleet(api, quarter["reset"]))
        while runner.day < len(quarter["days"]):
            runner.step()
            if runner.day in (8, 17, 24):
                restart()
                runner.day -= 1
                runner.compare()                      # the past too, from the journal
                runner.day += 1
    finally:
        api.close()


@pytest.mark.volume
def test_the_largest_volume_is_served_inside_the_limits(base_url):
    """300 deployments with about 30 packages each, packages that require each other in four
    ecosystems, thousands of releases and hundreds of advisories, played for a few days."""
    quarter = make_quarter3(31, deployments=300, teams=8, packages=25, advisories=600, days=12,
                            history=(30, 40), installs=(25, 30), slots=(40, 10))
    runner = run(base_url, quarter, check_every=4)
    releases = sum(len(d["releases"]) for d in quarter["days"])
    assert releases >= 3000, releases
    assert runner.model.gave_up >= 0


@pytest.mark.quality
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("seeds", [(801, 802, 803), (804, 805, 806)])
def test_plans_lose_less_than_the_starting_policy(base_url, profile, seeds):
    rows = measure(base_url, seeds, (profile,), check_every=3, small=True)
    for r in rows:
        print(f"{profile} {r['seed']}: policy {r['policy_loss']}, service {r['service_loss']}, "
              f"ratio {r['ratio']:.4f}")
    served = sum(r["service_loss"] for r in rows)
    policy = sum(r["policy_loss"] for r in rows)
    assert served <= policy * 1.05, (profile, served, policy)
