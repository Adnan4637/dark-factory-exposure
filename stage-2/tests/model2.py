"""An independent model of the stage 2 rules: stage 1's, with every package in its ecosystem,
versions compared in the ecosystem's order, slots shared per package and version, yanked
releases and frozen deployments. Written from the stage 1 and stage 2 spec text."""
from __future__ import annotations

from versions2 import inside as v_inside, order

BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))


def fix_by(opened: int, severity: int) -> int:
    return opened + next(days for floor, days in BANDS if severity >= floor)


def weight(criticality, severity, exploited_day, day, due) -> int:
    return (criticality * severity * (10 if exploited_day is not None and exploited_day <= day
                                      else 1) * (5 if day > due else 1))


def cost(upgrades) -> int:
    """Slots: a plain upgrade takes one of its own; upgrades of one package of another
    ecosystem to the same version take one together."""
    shared = {(u["ecosystem"], u["package"], order(u["ecosystem"], u["version"]))
              for u in upgrades if u["ecosystem"] != "plain"}
    return len(shared) + sum(u["ecosystem"] == "plain" for u in upgrades)


class Model:
    def __init__(self, reset: dict):
        self.deployments = {d["deployment_id"]: {"team_id": d["team_id"],
                                                 "criticality": d["criticality"],
                                                 "windows": list(d["windows"])}
                            for d in reset["deployments"]}
        self.releases: dict[tuple, dict] = {}       # (eco, package) -> {order key: text}
        self.yanked: dict[tuple, set] = {}
        self.advisories: dict[str, dict] = {}
        self.by_package: dict[tuple, list] = {}
        self.reported = {d: {} for d in self.deployments}   # d -> {(eco, pkg): text}
        self.last_scan = dict.fromkeys(self.deployments)
        self.open = {d: {} for d in self.deployments}
        self.freezes: dict[str, list] = {d: [] for d in self.deployments}
        self.highest = 0

    # --- told
    def release(self, eco, package, version, day):
        self.releases.setdefault((eco, package), {})[order(eco, version)] = version
        self.highest = max(self.highest, day)

    def yank(self, eco, package, version, day):
        self.yanked.setdefault((eco, package), set()).add(order(eco, version))
        self.highest = max(self.highest, day)

    def freeze(self, deployment_id, start, until, day):
        self.freezes[deployment_id].append((start, until))
        self.highest = max(self.highest, day)

    def advise(self, advisory):
        key = (advisory.get("ecosystem", "plain"), advisory["package"])
        self.advisories[advisory["advisory_id"]] = {**advisory, "key": key,
                                                    "exploited_day": None}
        self.by_package.setdefault(key, []).append(advisory["advisory_id"])
        self.highest = max(self.highest, advisory["day"])
        for deployment_id, running in self.reported.items():
            if key in running:
                self._refresh(deployment_id, advisory["day"])

    def exploited(self, advisory_id, day):
        self.advisories[advisory_id]["exploited_day"] = day
        self.highest = max(self.highest, day)

    def scan(self, deployment_id, day, packages: dict):
        self.reported[deployment_id] = dict(packages)
        self.last_scan[deployment_id] = day
        self.highest = max(self.highest, day)
        self._refresh(deployment_id, day)

    def change(self, deployment_id, day, **fields):
        self.deployments[deployment_id].update(fields)
        self.highest = max(self.highest, day)

    def planned(self, day):
        self.highest = max(self.highest, day)

    def _refresh(self, deployment_id, day):
        holding = {}
        for key, running in self.reported[deployment_id].items():
            for advisory_id in self.by_package.get(key, ()):
                if v_inside(key[0], running, self.advisories[advisory_id]["ranges"]):
                    holding[advisory_id] = (key, running)
        held = self.open[deployment_id]
        for advisory_id in [a for a in held if a not in holding]:
            del held[advisory_id]
        for advisory_id, (key, running) in holding.items():
            if advisory_id in held:
                held[advisory_id]["version"] = running
            else:
                held[advisory_id] = {"key": key, "version": running, "opened_day": day}

    # --- shown
    def due(self, advisory_id, opened):
        return fix_by(opened, self.advisories[advisory_id]["severity"])

    def exposures(self, ecosystem=None):
        rows = []
        for deployment_id in sorted(self.open):
            for advisory_id in sorted(self.open[deployment_id]):
                e = self.open[deployment_id][advisory_id]
                if ecosystem and e["key"][0] != ecosystem:
                    continue
                a = self.advisories[advisory_id]
                due = self.due(advisory_id, e["opened_day"])
                rows.append({"deployment_id": deployment_id, "advisory_id": advisory_id,
                             "ecosystem": e["key"][0], "package": e["key"][1],
                             "version": e["version"], "opened_day": e["opened_day"],
                             "fix_by": due, "exploited": a["exploited_day"] is not None,
                             "overdue": self.highest > due})
        return rows

    def weight_of(self, deployment_id, advisory_id, day):
        e = self.open[deployment_id][advisory_id]
        a = self.advisories[advisory_id]
        return weight(self.deployments[deployment_id]["criticality"], a["severity"],
                      a["exploited_day"], day, self.due(advisory_id, e["opened_day"]))

    def summary(self):
        rows = self.exposures()
        return {"day": self.highest, "open_exposures": len(rows),
                "overdue": sum(r["overdue"] for r in rows),
                "exploited_open": sum(r["exploited"] for r in rows),
                "risk": sum(self.weight_of(r["deployment_id"], r["advisory_id"], self.highest)
                            for r in rows)}

    def record(self, deployment_id):
        d = self.deployments[deployment_id]
        packages = [{"ecosystem": k[0], "package": k[1], "version": v}
                    for k, v in sorted(self.reported[deployment_id].items())]
        return {"deployment_id": deployment_id, "team_id": d["team_id"],
                "criticality": d["criticality"], "windows": d["windows"],
                "packages": packages, "last_scan_day": self.last_scan[deployment_id]}

    # --- plans
    def frozen(self, deployment_id, day):
        return any(a <= day <= b for a, b in self.freezes[deployment_id])

    def allowed(self, deployment_id, day):
        return day % 7 in self.deployments[deployment_id]["windows"] and \
            not self.frozen(deployment_id, day)

    def closers(self, advisory_id, key, running):
        """Released, not yanked versions newer than `running` outside every range, oldest
        first, as released."""
        ranges = self.advisories[advisory_id]["ranges"]
        eco = key[0]
        gone = self.yanked.get(key, set())
        at = order(eco, running)
        found = [(k, text) for k, text in self.releases.get(key, {}).items()
                 if k > at and k not in gone and not v_inside(eco, text, ranges)]
        return [text for _, text in sorted(found)]

    def policy(self, day, slots):
        """The starting policy of stage 2."""
        candidates = []
        for deployment_id, held in self.open.items():
            if not self.allowed(deployment_id, day):
                continue
            for advisory_id, e in held.items():
                if self.closers(advisory_id, e["key"], e["version"]):
                    candidates.append((-self.weight_of(deployment_id, advisory_id, day),
                                       deployment_id, advisory_id))
        candidates.sort()
        plan, used = [], set()
        for _, deployment_id, advisory_id in candidates:
            if cost(plan) >= slots:
                break
            e = self.open[deployment_id][advisory_id]
            eco, package = e["key"]
            if (deployment_id, eco, package) in used:
                continue
            for version in self.closers(advisory_id, e["key"], e["version"]):
                upgrade = {"deployment_id": deployment_id, "ecosystem": eco, "package": package,
                           "version": version}
                if cost(plan + [upgrade]) <= slots:
                    used.add((deployment_id, eco, package))
                    plan.append(upgrade)
                    break
        return plan

    def violations(self, day, slots, upgrades):
        """Rules 3 and 4, counting slots."""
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
            released = self.releases.get(key, {})
            if k not in released:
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
        taken = cost(upgrades)
        if taken > slots:
            problems.append(f"{len(upgrades)} upgrades take {taken} slots of {slots}")
        if taken < slots:
            for d, held in self.open.items():
                if not self.allowed(d, day):
                    continue
                for advisory_id, e in held.items():
                    eco, p = e["key"]
                    if (d, eco, p) not in done and \
                            self.closers(advisory_id, e["key"], e["version"]):
                        problems.append(f"{taken} of {slots} slots used while {d} {eco} {p} "
                                        f"could close {advisory_id}")
        return problems
