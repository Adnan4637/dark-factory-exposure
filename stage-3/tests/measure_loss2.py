"""Measure a running stage 2 service's plans against the stage 2 starting policy.

    python measure_loss2.py --base-url http://127.0.0.1:18080 --seeds 801,802,803 [--json out.json]

The same quarter is played twice per seed: with the starting policy planning (no service) and
against the service, whose every answer is also checked against the model. Loss is the sum over
days of the weights of the exposures that hold once the day's plan has been carried out. Lower
is better; a ratio below 1 means the service plans better than the policy.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from api import Api  # noqa: E402
from conftest import Fleet  # noqa: E402
from sim2 import Runner2, quarter_for  # noqa: E402


def measure(base_url: str, seeds, check_every: int = 1) -> list[dict]:
    rows = []
    for seed in seeds:
        quarter = quarter_for(seed)
        policy = Runner2(quarter, None)
        policy.play()
        api = Api(base_url)
        started = time.monotonic()
        try:
            served = Runner2(quarter, Fleet(api, quarter["reset"]), check_every=check_every)
            served.play()
        finally:
            api.close()
        offered = sum(s for _, s, _ in served.plans)
        used = sum(n for _, _, n in served.plans)
        rows.append({"seed": seed, "days": len(quarter["days"]),
                     "deployments": len(quarter["reset"]["deployments"]),
                     "advisories": sum(len(d["advisories"]) for d in quarter["days"]),
                     "slots_per_weekday": quarter["days"][0]["slots"],
                     "policy_loss": policy.loss, "service_loss": served.loss,
                     "ratio": served.loss / policy.loss if policy.loss else 1.0,
                     "upgrades": used, "slots_offered": offered,
                     "seconds": round(time.monotonic() - started, 1),
                     "slowest_request": round(api.slowest, 3)})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--seeds", default="801,802,803,804,805,806")
    parser.add_argument("--check-every", type=int, default=3)
    parser.add_argument("--json")
    args = parser.parse_args()
    rows = measure(args.base_url, [int(s) for s in args.seeds.split(",")], args.check_every)
    print(f"{'seed':>5} {'dep':>4} {'adv':>4} {'days':>4} {'slots':>5} {'policy loss':>14} "
          f"{'service loss':>14} {'ratio':>7} {'slowest':>8}")
    for r in rows:
        print(f"{r['seed']:>5} {r['deployments']:>4} {r['advisories']:>4} {r['days']:>4} "
              f"{r['slots_per_weekday']:>5} {r['policy_loss']:>14} {r['service_loss']:>14} "
              f"{r['ratio']:>7.4f} {r['slowest_request']:>8}")
    policy = sum(r["policy_loss"] for r in rows)
    service = sum(r["service_loss"] for r in rows)
    print(f"total: policy {policy}, service {service}, ratio {service / policy:.4f}")
    worst = sorted(rows, key=lambda r: -r["ratio"])[:3]
    print("worst seeds:", ", ".join(f"{r['seed']} ({r['ratio']:.4f})" for r in worst))
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
