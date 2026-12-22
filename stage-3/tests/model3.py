"""An independent model of stage 3: stage 2's, where a release requires versions of other packages
of its ecosystem, exposures name the top-level packages that bring them in, a plan's upgrades of a
deployment must leave the requirements holding (rule 3) and rule 4 speaks of sets of upgrades, and
the past can be read back with `as_of`. Written from the stage 1, 2 and 3 spec text.

`Model.view(as_of)` is the model of the fleet as it stood at the end of a day; it answers
`exposures`, `summary` and `record` like the model itself.
"""
from __future__ import annotations

import copy

from model2 import Model as Model2, cost, weight
from versions2 import inside as v_inside, order


def holds(eco: str, version, wanted: dict) -> bool:
    """A requirement's range `wanted` holds when the package runs at a version inside it."""
    return version is not None and v_inside(eco, version, [wanted])


def tops(running: dict, needs) -> dict:
    """For each package key of `running` ({key: version text}), the names of the top-level
    packages that reach it by following requirements between packages that run, sorted.
    `needs(key, text)` lists what a package's release requires as (key, range)."""
    edges = {k: [d for d, _ in needs(k, v) if d in running and d != k]
             for k, v in running.items()}
    required = {d for found in edges.values() for d in found}
    reached: dict = {k: set() for k in running}
    for top in (k for k in running if k not in required):
        seen, todo = set(), [top]
        while todo:
            k = todo.pop()
            if k in seen:
                continue
            seen.add(k)
            reached[k].add(top[1])
            todo.extend(edges[k])
    return {k: sorted(names) for k, names in reached.items()}


class Model(Model2):
    def __init__(self, reset: dict):
        super().__init__(reset)
        self.requires: dict[tuple, dict] = {}      # (eco, package) -> {order key: [(dep key, range)]}
        self.timeline: dict[int, dict] = {}        # day -> the fleet at the end of that day
        self.imported = 0                          # an import's highest day: the past before is gone
        self.gave_up = 0                           # searches for a set that ran past the budget

    # --- the past
    def _snap(self) -> dict:
        return {"open": {d: {a: dict(e) for a, e in held.items()} for d, held in self.open.items()},
                "reported": {d: dict(r) for d, r in self.reported.items()},
                "last_scan": dict(self.last_scan),
                "deployments": {d: {**v, "windows": list(v["windows"])}
                                for d, v in self.deployments.items()},
                "exploited": {a: x["exploited_day"] for a, x in self.advisories.items()}}

    def _advance(self, day: int) -> None:
        if day > self.highest:
            self.timeline[self.highest] = self._snap()

    def view(self, as_of: int | None = None) -> "Model":
        """The fleet at the end of day `as_of` (the current one when it is not in the past)."""
        if as_of is None or as_of >= self.highest:
            return self
        keys = [k for k in self.timeline if k <= as_of]
        snap = self.timeline[max(keys)] if keys else None
        past = copy.copy(self)
        if snap is None:
            raise KeyError(f"no state before day {as_of}")
        past.open, past.reported, past.last_scan = snap["open"], snap["reported"], snap["last_scan"]
        past.deployments = snap["deployments"]
        past.advisories = {a: {**x, "exploited_day": snap["exploited"].get(a)}
                           for a, x in self.advisories.items()}
        past.highest = as_of
        return past

    def readable(self, as_of: int) -> bool:
        return 0 <= as_of <= self.highest and as_of >= self.imported

    # --- told (each first moves the past into the timeline when the day is new)
    def release(self, eco, package, version, day, requires=None):
        self._advance(day)
        super().release(eco, package, version, day)
        self.requires.setdefault((eco, package), {})[order(eco, version)] = [
            ((eco, r["package"]), r["range"]) for r in requires or []]

    def yank(self, eco, package, version, day):
        self._advance(day)
        super().yank(eco, package, version, day)

    def freeze(self, deployment_id, start, until, day):
        self._advance(day)
        super().freeze(deployment_id, start, until, day)

    def advise(self, advisory):
        self._advance(advisory["day"])
        super().advise(advisory)

    def exploited(self, advisory_id, day):
        self._advance(day)
        super().exploited(advisory_id, day)

    def scan(self, deployment_id, day, packages):
        self._advance(day)
        super().scan(deployment_id, day, packages)

    def change(self, deployment_id, day, **fields):
        self._advance(day)
        super().change(deployment_id, day, **fields)

    def planned(self, day):
        self._advance(day)
        super().planned(day)

    def needs(self, key: tuple, version: str) -> list:
        """What the release of `key` that `version` is the same version as requires."""
        return self.requires.get(key, {}).get(order(key[0], version), [])

    # --- shown
    def exposures(self, ecosystem=None):
        rows = super().exposures(ecosystem)
        via: dict = {}
        for row in rows:
            d = row["deployment_id"]
            if d not in via:
                via[d] = tops(self.reported[d], self.needs)
            row["via"] = via[d][(row["ecosystem"], row["package"])]
        return rows

    def record(self, deployment_id):
        return super().record(deployment_id)

    # --- rule 3
    def broken(self, d: str, upgrades: list):
        """The first requirement on or of a package `upgrades` move on `d` that does not hold
        once they are carried out together, or None."""
        running = dict(self.reported[d])
        moved = set()
        for u in upgrades:
            if u["deployment_id"] == d:
                key = (u["ecosystem"], u["package"])
                running[key] = u["version"]
                moved.add(key)
        for key, version in sorted(running.items()):
            for dep, wanted in self.needs(key, version):
                if (key in moved or dep in moved) and \
                        not holds(key[0], running.get(dep), wanted):
                    return key, version, dep, wanted, running.get(dep)
        return None

    def plan_problems(self, day: int, slots: int, upgrades) -> list[str]:
        """Rule 3, with the requirement sentence and slots counted."""
        problems, done = [], set()
        if not isinstance(upgrades, list):
            return ["upgrades is not a list"]
        for u in upgrades:
            if not isinstance(u, dict) or not {"deployment_id", "ecosystem", "package",
                                               "version"} <= set(u):
                problems.append(f"not an upgrade: {u}")
                continue
            d, eco, p, v = u["deployment_id"], u["ecosystem"], u["package"], u["version"]
            key = (eco, p)
            if d not in self.deployments:
                problems.append(f"unknown deployment {d}")
                continue
            if day % 7 not in self.deployments[d]["windows"]:
                problems.append(f"{d} is outside its windows on day {day}")
            if self.frozen(d, day):
                problems.append(f"{d} is frozen on day {day}")
            running = self.reported[d].get(key)
            if running is None:
                problems.append(f"{d} does not run {eco} {p}")
                continue
            try:
                k = order(eco, v)
            except ValueError:
                problems.append(f"{v} is not a {eco} version")
                continue
            if k not in self.releases.get(key, {}):
                problems.append(f"{eco} {p} {v} is not released")
            if k in self.yanked.get(key, set()):
                problems.append(f"{eco} {p} {v} is yanked")
            if not k > order(eco, running):
                problems.append(f"{eco} {p} {v} is not newer than {running}")
            if (d, eco, p) in done:
                problems.append(f"{d} {eco} {p} upgraded twice")
            done.add((d, eco, p))
        if problems:
            return problems
        if cost(upgrades) > slots:
            problems.append(f"{len(upgrades)} upgrades take {cost(upgrades)} slots of {slots}")
        for d in sorted({u["deployment_id"] for u in upgrades}):
            found = self.broken(d, upgrades)
            if found:
                key, version, dep, wanted, there = found
                problems.append(f"{d}: {key[1]} {version} requires {dep[1]} in {wanted}, which "
                                f"would run {there}")
        return problems

    # --- rule 4
    def newer_options(self, d: str, key: tuple, banned: set) -> list:
        """Released, unyanked versions newer than what `d` runs of `key`, oldest first."""
        running = self.reported[d].get(key)
        if running is None or (d, key) in banned:
            return []
        gone = self.yanked.get(key, set())
        at = order(key[0], running)
        return [text for k, text in sorted(self.releases.get(key, {}).items())
                if k > at and k not in gone]

    BUDGET = 40000          # search nodes for one exposure; past it the search gives up (see `gave_up`)
    MOST = 4                # `policy` looks for sets of at most this many upgrades

    def closing_sets(self, d: str, key: tuple, targets: list, base: list, slots: int,
                     limit: int | None = None):
        """Sets of upgrades of `d` that rule 3 lets join `base` (the plan) together and that move
        `key` to one of `targets`; `limit` caps the number of upgrades in a set. Each is a list.
        A requirement left broken is mended by moving the required package into its range or the
        requiring one to a newer release, each package at most once."""
        taken = {(u["deployment_id"], (u["ecosystem"], u["package"])) for u in base}
        seen: set = set()
        nodes = [0]

        def upgrade(k, v):
            return {"deployment_id": d, "ecosystem": k[0], "package": k[1], "version": v}

        def search(chosen: dict):
            fingerprint = frozenset(chosen.items())
            if fingerprint in seen:
                return
            seen.add(fingerprint)
            nodes[0] += 1
            if nodes[0] > self.BUDGET:
                self.gave_up += 1
                return
            extra = [upgrade(k, v) for k, v in sorted(chosen.items())]
            if cost(base + extra) > slots:
                return
            found = self.broken(d, base + extra)
            if found is None:
                yield extra
                return
            holder, _, dep, wanted, _ = found
            if limit is not None and len(chosen) >= limit:
                return
            options = [(dep, v) for v in self.newer_options(d, dep, taken)
                       if dep not in chosen and holds(dep[0], v, wanted)]
            options += [(holder, v) for v in self.newer_options(d, holder, taken)
                        if holder not in chosen]
            for k, v in options:
                yield from search({**chosen, k: v})

        for v in targets:
            yield from search({key: v})

    def exposure_targets(self, d: str, advisory_id: str, key: tuple) -> list:
        """The versions that would close the exposure: newer, released, unyanked, outside every
        range of its advisory."""
        ranges = self.advisories[advisory_id]["ranges"]
        return [t for t in self.newer_options(d, key, set())
                if not v_inside(key[0], t, ranges)]

    def closable(self, d: str, day: int, plan: list, slots: int) -> list:
        """The exposures of `d` that some set of upgrades of `d`, which rule 3 lets join the
        plan together, would close."""
        if not self.allowed(d, day):
            return []
        taken = {(u["ecosystem"], u["package"]) for u in plan if u["deployment_id"] == d}
        found = []
        for advisory_id, e in self.open[d].items():
            key = e["key"]
            if key in taken:
                continue
            targets = self.exposure_targets(d, advisory_id, key)
            if any(True for _ in self.closing_sets(d, key, targets, plan, slots)):
                found.append(advisory_id)
        return found

    def violations(self, day: int, slots: int, upgrades) -> list[str]:
        problems = self.plan_problems(day, slots, upgrades)
        if problems or cost(upgrades) >= slots:
            return problems
        for d in self.open:
            for advisory_id in self.closable(d, day, upgrades, slots):
                problems.append(f"{cost(upgrades)} of {slots} slots used while a set of "
                                f"upgrades of {d} could close {advisory_id}")
        return problems

    # --- the starting policy of stage 3
    def policy(self, day: int, slots: int) -> list:
        """The starting policy: walk the list (weight, highest first), adding an upgrade for each
        exposure that has a closing version rule 3 allows; walk again when a walk added one; when
        a walk adds nothing, add the smallest set that closes the first exposure some set closes."""
        plan: list = []
        ranked = []
        for d, held in self.open.items():
            if not self.allowed(d, day):
                continue
            for advisory_id, e in held.items():
                ranked.append((-self.weight_of(d, advisory_id, day), d, advisory_id))
        ranked.sort()
        while True:
            added = False
            for _, d, advisory_id in ranked:
                eco, package = key = self.open[d][advisory_id]["key"]
                if any(u["deployment_id"] == d and (u["ecosystem"], u["package"]) == key
                       for u in plan):
                    continue
                for version in self.exposure_targets(d, advisory_id, key):
                    up = {"deployment_id": d, "ecosystem": eco, "package": package,
                          "version": version}
                    if not self.plan_problems(day, slots, plan + [up]):
                        plan.append(up)
                        added = True
                        break
            if added:
                continue
            for _, d, advisory_id in ranked:
                key = self.open[d][advisory_id]["key"]
                if any(u["deployment_id"] == d and (u["ecosystem"], u["package"]) == key
                       for u in plan):
                    continue
                best = self.fewest(d, advisory_id, key, plan, slots)
                if best:
                    plan.extend(best)
                    added = True
                    break
            if not added:
                return plan

    def fewest(self, d, advisory_id, key, plan, slots):
        """A set of the fewest upgrades of `d` that closes the exposure and that rule 3 allows."""
        targets = self.exposure_targets(d, advisory_id, key)
        for size in range(1, self.MOST + 1):
            for chosen in self.closing_sets(d, key, targets, plan, slots, limit=size):
                if len(chosen) <= size:
                    return chosen
        return None
