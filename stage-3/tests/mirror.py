"""A service and the model, told the same things. Each call goes to the service first and to the
model only when the service accepted it, so a test can keep working from the model's view."""
from __future__ import annotations

from api import ok
from model2 import cost
from model3 import Model


def key_of(eco: str, package: str) -> str:
    return package if eco == "plain" else f"{eco}/{package}"


class Mirror:
    def __init__(self, fleet, body: dict):
        self.fleet, self.model = fleet, Model(body)

    # --- telling
    def release(self, eco, package, version, day=0, requires=None):
        """`requires` is a list of (package, introduced, fixed)."""
        wanted = [{"package": p, "range": {"introduced": i, "fixed": f}}
                  for p, i, f in requires or []]
        ok(self.fleet.release(package, version, day, None if eco == "plain" else eco,
                              requires=wanted if requires is not None else None), 201)
        self.model.release(eco, package, version, day, wanted)

    def advisory(self, advisory_id, eco, package, ranges, severity=50, day=0):
        ok(self.fleet.advisory(advisory_id, package, day, ranges, severity,
                               ecosystem=None if eco == "plain" else eco), 201)
        self.model.advise({"advisory_id": advisory_id, "ecosystem": eco, "package": package,
                           "ranges": ranges, "severity": severity, "day": day})

    def exploit(self, advisory_id, day=0):
        ok(self.fleet.exploit(advisory_id, day), 200)
        self.model.exploited(advisory_id, day)

    def scan(self, deployment_id, day, packages: dict):
        """`packages` is {(eco, package): version}."""
        rows = [{"package": p, "version": v} if e == "plain"
                else {"ecosystem": e, "package": p, "version": v}
                for (e, p), v in sorted(packages.items())]
        ok(self.fleet.scan(deployment_id, day, rows), 200)
        self.model.scan(deployment_id, day, packages)

    def yank(self, eco, package, version, day=0):
        ok(self.fleet.yank(package, version, day, None if eco == "plain" else eco), 200)
        self.model.yank(eco, package, version, day)

    def freeze(self, deployment_id, start, until, day=0, token=None):
        ok(self.fleet.freeze(deployment_id, start, until, day, token), 201)
        self.model.freeze(deployment_id, start, until, day)

    # --- asking
    def plan(self, day, slots):
        """Ask for the plan, check it against rules 3 and 4, and return its upgrades."""
        body = ok(self.fleet.plan(day, slots), 201).json()
        assert set(body) == {"plan"}
        plan = body["plan"]
        assert plan["day"] == day and plan["slots"] == slots
        upgrades = plan["upgrades"]
        if isinstance(upgrades, list):          # the stage 1 service writes no ecosystem
            upgrades = [u if not isinstance(u, dict) or "ecosystem" in u
                        else {"ecosystem": "plain", **u} for u in upgrades]
        problems = self.model.violations(day, slots, upgrades)
        assert not problems, f"plan for day {day}, {slots} slots: {problems}"
        self.model.planned(day)
        return upgrades

    def slots_taken(self, upgrades) -> int:
        return cost(upgrades)


def compare(fleet, model) -> None:
    """Every exposure, the summary and each deployment's record equal the model's."""
    want = model.exposures()
    got = fleet.all_exposures()
    keys = list(want[0]) if want else []
    if getattr(fleet.api, "legacy", 0):          # an earlier stage's checks read without `via`
        want = [{k: v for k, v in row.items() if k != "via"} for row in want]
        keys = [k for k in keys if k != "via"]
    got = [{k: row.get(k, "(missing)") for k in keys} for row in got] if want else got
    assert got == want, (f"{len(got)} exposures listed, {len(want)} expected; only listed: "
                         f"{[r for r in got if r not in want][:2]}; only expected: "
                         f"{[r for r in want if r not in got][:2]}")
    summary = fleet.summary()
    expect = model.summary()
    assert {k: summary.get(k) for k in expect} == expect, (summary, expect)
    for deployment_id in model.deployments:
        record = fleet.deployment(deployment_id)
        shown = model.record(deployment_id)
        assert {k: record.get(k, "(missing)") for k in shown} == shown, (record, shown)


def compare_past(fleet, model, days, sample=None) -> None:
    """Reads as of each day in `days` equal the model's view of the fleet at the end of it. With
    `sample` (a random.Random) only three deployments' records are read for each day."""
    for day in days:
        past = model.view(day)
        want = past.exposures()
        got = fleet.all_exposures(as_of=day)
        keys = list(want[0]) if want else []
        got = [{k: row.get(k, "(missing)") for k in keys} for row in got] if want else got
        assert got == want, (f"as of {day}: {len(got)} listed, {len(want)} expected; only listed "
                             f"{[r for r in got if r not in want][:2]}; only expected "
                             f"{[r for r in want if r not in got][:2]}")
        summary = ok(fleet.get(fleet.ops, "/summary", as_of=day)).json()
        expect = past.summary()
        assert {k: summary.get(k) for k in expect} == expect, (day, summary, expect)
        chosen = sorted(past.deployments)
        if sample is not None:
            chosen = sample.sample(chosen, min(3, len(chosen)))
        for deployment_id in chosen:
            record = ok(fleet.get(fleet.ops, f"/deployments/{deployment_id}",
                                  as_of=day)).json()["deployment"]
            shown = past.record(deployment_id)
            assert {k: record.get(k, "(missing)") for k in shown} == shown, (day, record, shown)
