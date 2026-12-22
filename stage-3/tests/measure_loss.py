"""Measure a running service's plans against the plain section 14 policy.

    python measure_loss.py --base-url http://127.0.0.1:18080 --seeds 301,302,303 [--json out.json]

For each seed the same quarter is played twice: once with the policy of section 14 doing the
planning (no service involved) and once against the service, which must also answer every
request as the model expects and keep every plan inside rules 3 and 4 of section 1.
Loss is the sum over days of the weights of the exposures that hold once the day's plan has
been carried out (section 11). Lower is better; ratio < 1 means the service plans better than
the policy.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from legacy_api import Api  # noqa: E402
from sim import Runner, quarter_for  # noqa: E402


def measure(base_url: str, seeds, check_every: int = 1) -> list[dict]:
    rows = []
    for seed in seeds:
        quarter = quarter_for(seed)
        policy = Runner(quarter, None)
        policy.play()
        api = Api(base_url)
        started = time.monotonic()
        try:
            served = Runner(quarter, api, check_every=check_every)
            served.play()
        finally:
            api.close()
        slots = sum(s for _, s, _ in served.plans)
        used = sum(n for _, _, n in served.plans)
        rows.append({"seed": seed, "days": len(quarter["days"]),
                     "deployments": len(quarter["reset"]["deployments"]),
                     "advisories": sum(len(d["advisories"]) for d in quarter["days"]),
                     "slots_per_weekday": quarter["days"][0]["slots"],
                     "policy_loss": policy.loss, "service_loss": served.loss,
                     "ratio": served.loss / policy.loss if policy.loss else 1.0,
                     "slots_used": used, "slots_offered": slots,
                     "seconds": round(time.monotonic() - started, 1),
                     "slowest_request": round(api.slowest, 3)})
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--seeds", default="301,302,303,304,305,306")
    parser.add_argument("--json")
    args = parser.parse_args()
    rows = measure(args.base_url, [int(s) for s in args.seeds.split(",")])
    print(f"{'seed':>5} {'dep':>4} {'adv':>4} {'days':>4} {'slots':>5} {'policy loss':>14} "
          f"{'service loss':>14} {'ratio':>7} {'used/offered':>13}")
    for r in rows:
        print(f"{r['seed']:>5} {r['deployments']:>4} {r['advisories']:>4} {r['days']:>4} "
              f"{r['slots_per_weekday']:>5} {r['policy_loss']:>14} {r['service_loss']:>14} "
              f"{r['ratio']:>7.4f} {r['slots_used']:>6}/{r['slots_offered']:<6}")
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
