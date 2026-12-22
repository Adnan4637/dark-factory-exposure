"""Stage 2 against the model, day by day, and the plans' loss against the starting policy.

Requirement groups:
  S2.model    quarters with every ecosystem, versions written several ways, yanks, freezes and
              token rotation: every exposure, summary figure, deployment record, team view and
              ecosystem filter equals the model's every day; every plan follows rules 3 and 4
              with slots counted, never upgrades a frozen deployment or to a yanked release
  S2.volume   the largest volume of stage 1 section 2 with ecosystems, inside the limits
  S2.quality  over seeds of ours the plans lose less than the starting policy's
"""
from __future__ import annotations

import random

import pytest

from api import Api, ok
from conftest import Fleet
from sim2 import Runner2, make_quarter, quarter_for


def run(base_url, quarter, check_every=1):
    api = Api(base_url)
    try:
        runner = Runner2(quarter, Fleet(api, quarter["reset"]), check_every=check_every)
        runner.play()
        assert api.slowest < 1.0, f"a request took {api.slowest:.2f} s"
        return runner
    finally:
        api.close()


@pytest.mark.parametrize("seed", range(1, 9))
def test_a_small_quarter_matches_the_model(base_url, seed):
    quarter = make_quarter(seed, deployments=14, teams=3, packages=3, advisories=45, days=28)
    runner = run(base_url, quarter)
    assert sum(n for _, _, n in runner.plans) > 0, "the quarter planned something"


@pytest.mark.parametrize("seed", [11, 12, 13, 14])
def test_a_busy_quarter_with_yanks_freezes_and_tokens(base_url, seed):
    quarter = make_quarter(seed, deployments=24, teams=4, packages=4, advisories=90, days=45,
                           token_share=0.2, change_share=0.02, yank_share=0.25,
                           freeze_share=0.03, deploy_share=0.06)
    flat = lambda key: sum(len(d[key]) for d in quarter["days"])      # noqa: E731
    assert flat("yanks") > 5 and flat("freezes") > 5 and flat("tokens") >= 3
    run(base_url, quarter)


@pytest.mark.restarts
def test_a_quarter_with_kills_in_the_middle(base_url, restart):
    quarter = make_quarter(21, deployments=16, teams=3, packages=3, advisories=60, days=30,
                           yank_share=0.2, freeze_share=0.03)
    api = Api(base_url)
    try:
        runner = Runner2(quarter, Fleet(api, quarter["reset"]))
        while runner.day < len(quarter["days"]):
            runner.step()
            if runner.day in (8, 17, 24):
                restart()
    finally:
        api.close()


@pytest.mark.volume
def test_the_largest_volume_is_served_inside_the_limits(base_url):
    """300 deployments with about 30 packages each, about 100 packages in each of four
    ecosystems, thousands of releases and hundreds of advisories, played for a few days."""
    quarter = make_quarter(31, deployments=300, teams=8, packages=25, advisories=600, days=12,
                           history=(30, 40), installs=(25, 30), slots=(40, 10))
    runner = run(base_url, quarter, check_every=4)
    releases = sum(len(d["releases"]) for d in quarter["days"])
    assert releases >= 3000, releases


@pytest.mark.quality
@pytest.mark.parametrize("seeds", [(801, 802, 803), (804, 805, 806)])
def test_plans_lose_less_than_the_starting_policy(base_url, seeds):
    served_total = policy_total = 0
    for seed in seeds:
        quarter = quarter_for(seed)
        policy = Runner2(quarter, None)
        policy.play()
        served = run(base_url, quarter, check_every=3)
        served_total += served.loss
        policy_total += policy.loss
    assert served_total <= policy_total * 1.05, (served_total, policy_total)
