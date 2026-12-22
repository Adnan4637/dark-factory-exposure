"""Randomised quarters checked against the model (spec sections 1, 8, 9, 10, 11).

Each quarter is played day by day: releases, advisories, exploit flags, changes, new tokens,
scans of what teams deployed, a plan carried out. After every day the service's exposures
(paged at random sizes), summary, team views and deployment records must equal the model's,
and every plan must follow rules 3 and 4 of section 1.

Requirement groups:
  R9.exposures  open / close / reopen, opened_day, fix_by, exploited, overdue, order, paging
  R11.summary   weights and counts
  R1.rule3-4    every plan, every day
  R5.tokens     rotations in the middle of a quarter
  R2.restart    the same quarter with kills in the middle
"""
from __future__ import annotations

import pytest

from legacy_api import Api
from sim import Runner, make_quarter


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5, 6])
def test_a_small_quarter_matches_the_model(base_url, seed):
    quarter = make_quarter(seed, deployments=10, teams=3, packages=8, advisories=40, days=35)
    api = Api(base_url)
    try:
        Runner(quarter, api, rng_seed=seed).play()
    finally:
        api.close()


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_a_busy_quarter_with_many_changes_and_tokens(base_url, seed):
    quarter = make_quarter(seed, deployments=15, teams=4, packages=10, advisories=70, days=40,
                           token_share=0.4, change_share=0.08, deploy_share=0.12,
                           slots=(4, 2))
    api = Api(base_url)
    try:
        runner = Runner(quarter, api, rng_seed=seed)
        runner.play()
        assert sum(n for _, _, n in runner.plans) > 0, "no upgrade was ever planned"
    finally:
        api.close()


@pytest.mark.parametrize("seed", [21, 22])
def test_scarce_and_ample_slots(base_url, seed):
    for slots in ((1, 1), (200, 200)):
        quarter = make_quarter(seed, deployments=12, teams=3, packages=8, advisories=50, days=30,
                               slots=slots)
        api = Api(base_url)
        try:
            Runner(quarter, api, rng_seed=seed).play()
        finally:
            api.close()


@pytest.mark.restarts
@pytest.mark.parametrize("seed", [31, 32])
def test_a_quarter_with_kills_in_the_middle(base_url, restart, seed):
    quarter = make_quarter(seed, deployments=10, teams=3, packages=8, advisories=45, days=36,
                           token_share=0.2)
    api = Api(base_url)
    runner = Runner(quarter, api, rng_seed=seed)
    try:
        while runner.day < len(quarter["days"]):
            runner.step()
            if runner.day in (9, 10, 22):
                restart()
                api.close()
                api = Api(base_url)
                runner.api = api
    finally:
        api.close()
