"""A service and the model, told the same things. Each call goes to the service first and to the
model only when the service accepted it, so a test can keep working from the model's view."""
from __future__ import annotations

from api import ok
from model2 import Model, cost


def key_of(eco: str, package: str) -> str:
    return package if eco == "plain" else f"{eco}/{package}"


class Mirror:
    def __init__(self, fleet, body: dict):
        self.fleet, self.model = fleet, Model(body)

    # --- telling
    def release(self, eco, package, version, day=0):
        ok(self.fleet.release(package, version, day, None if eco == "plain" else eco), 201)
        self.model.release(eco, package, version, day)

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
        rows = [{"ecosystem": e, "package": p, "version": v}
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
        problems = self.model.violations(day, slots, upgrades)
        assert not problems, f"plan for day {day}, {slots} slots: {problems}"
        self.model.planned(day)
        return upgrades

    def slots_taken(self, upgrades) -> int:
        return cost(upgrades)
