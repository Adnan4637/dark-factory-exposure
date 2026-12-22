"""Volume (spec section 2) and the quality of plans (section 14).

Requirement groups:
  R2.volume    20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories,
               30 packages per deployment: every request inside 1 s, every answer right
  R2.export    export and import at that volume, then the same answers
  R14.quality  loss no worse than the plain section 14 policy on several quarters
"""
from __future__ import annotations

import time

import pytest

from legacy_api import Api
from api import ok
from measure_loss import measure
from sim import Runner, make_quarter

QUALITY_SEEDS = [601, 602, 603, 604, 605, 606]


@pytest.mark.volume
def test_the_largest_volume_is_served_inside_the_limits(base_url, restart):
    quarter = make_quarter(901, deployments=300, teams=20, packages=100, advisories=600,
                           days=40, history=(26, 28), installs=(25, 30), slots=(60, 20))
    releases = sum(len(d["releases"]) for d in quarter["days"])
    assert releases <= 3000, releases
    api = Api(base_url)
    runner = Runner(quarter, api, check_every=4, rng_seed=9)
    try:
        started = time.monotonic()
        runner.play()
        assert api.slowest < 1.0
        runner.day -= 1                          # compare once more on the final day
        runner.compare()
        runner.day += 1
        # export and import at this volume
        began = time.monotonic()
        resp = api.get("/_test/export", timeout=10.0)
        took = time.monotonic() - began
        ok(resp, 200)
        assert took < 10.0, f"export took {took:.1f} s"
        document = resp.json()
        began = time.monotonic()
        imported = api.post("/_test/import", document, key=None, timeout=10.0)
        assert imported.status_code == 204, imported.text[:200]
        assert time.monotonic() - began < 10.0
        runner.day -= 1
        runner.compare()
        runner.day += 1
        restart()
        api.close()
        api = Api(base_url)
        runner.api = api
        runner.day -= 1
        runner.compare()
        runner.day += 1
        print(f"volume quarter: {time.monotonic() - started:.0f} s, {runner.requests} requests, "
              f"slowest {api.slowest:.3f} s")
    finally:
        api.close()


@pytest.mark.quality
def test_plans_are_no_worse_than_the_section_14_policy(base_url):
    rows = measure(base_url, QUALITY_SEEDS, check_every=3)
    for r in rows:
        print(f"seed {r['seed']}: policy {r['policy_loss']}, service {r['service_loss']}, "
              f"ratio {r['ratio']:.4f}, slots {r['slots_used']}/{r['slots_offered']}")
    policy = sum(r["policy_loss"] for r in rows)
    service = sum(r["service_loss"] for r in rows)
    print(f"total ratio {service / policy:.4f}")
    assert service <= policy, f"total loss {service} is above the policy's {policy}"
    worse = [r for r in rows if r["ratio"] > 1.10]
    assert not worse, f"quarters where the plans lose 10% or more to the policy: {worse}"
