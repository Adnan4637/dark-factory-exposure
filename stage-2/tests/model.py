"""An independent model of the stage 1 rules, written from the spec text (sections 1, 3, 8, 9,
10, 11 and 14). It holds what the service has been told and answers what the service should
show. It is the oracle of the randomised and volume checks, and the plain section 14 policy the
plan measurements compare against."""
from __future__ import annotations

import re

VERSION = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})",
                     re.ASCII)
BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))


def vkey(text: str) -> tuple[int, int, int]:
    found = VERSION.fullmatch(text)
    if not found:
        raise ValueError(text)
    return tuple(int(p) for p in found.groups())


def inside(text: str, ranges: list[dict]) -> bool:
    at = vkey(text)
    return any((r["introduced"] is None or at >= vkey(r["introduced"]))
               and (r["fixed"] is None or at < vkey(r["fixed"])) for r in ranges)


def fix_by(opened: int, severity: int) -> int:
    return opened + next(days for floor, days in BANDS if severity >= floor)


def weight(criticality: int, severity: int, exploited_day, day: int, due: int) -> int:
    return (criticality * severity * (10 if exploited_day is not None and exploited_day <= day
                                      else 1) * (5 if day > due else 1))


class Model:
    """What the service has been told (spec sections 8 and 9)."""

    def __init__(self, reset: dict):
        self.deployments = {d["deployment_id"]: {"team_id": d["team_id"],
                                                 "criticality": d["criticality"],
                                                 "windows": list(d["windows"])}
                            for d in reset["deployments"]}
        self.releases: dict[str, set[str]] = {}
        self.advisories: dict[str, dict] = {}
        self.by_package: dict[str, list[str]] = {}
        self.reported: dict[str, dict[str, str]] = {d: {} for d in self.deployments}
        self.last_scan: dict[str, int | None] = dict.fromkeys(self.deployments)
        self.open: dict[str, dict[str, dict]] = {d: {} for d in self.deployments}
        self.highest = 0

    # --- what the feed, the scanner and operations tell it
    def release(self, package: str, version: str, day: int) -> None:
        self.releases.setdefault(package, set()).add(version)
        self.highest = max(self.highest, day)

    def advise(self, advisory: dict) -> None:
        self.advisories[advisory["advisory_id"]] = {**advisory, "exploited_day": None}
        self.by_package.setdefault(advisory["package"], []).append(advisory["advisory_id"])
        self.highest = max(self.highest, advisory["day"])
        for deployment_id, running in self.reported.items():
            if advisory["package"] in running:
                self._refresh(deployment_id, advisory["day"])

    def exploited(self, advisory_id: str, day: int) -> None:
        self.advisories[advisory_id]["exploited_day"] = day
        self.highest = max(self.highest, day)

    def scan(self, deployment_id: str, day: int, packages: dict[str, str]) -> None:
        self.reported[deployment_id] = dict(packages)
        self.last_scan[deployment_id] = day
        self.highest = max(self.highest, day)
        self._refresh(deployment_id, day)

    def change(self, deployment_id: str, day: int, **fields) -> None:
        self.deployments[deployment_id].update(fields)
        self.highest = max(self.highest, day)

    def planned(self, day: int) -> None:
        self.highest = max(self.highest, day)

    def _refresh(self, deployment_id: str, day: int) -> None:
        holding = {}
        for package, running in self.reported[deployment_id].items():
            for advisory_id in self.by_package.get(package, ()):
                if inside(running, self.advisories[advisory_id]["ranges"]):
                    holding[advisory_id] = (package, running)
        held = self.open[deployment_id]
        for advisory_id in [a for a in held if a not in holding]:
            del held[advisory_id]
        for advisory_id, (package, running) in holding.items():
            if advisory_id in held:
                held[advisory_id]["version"] = running
            else:
                held[advisory_id] = {"package": package, "version": running, "opened_day": day}

    # --- what it should show
    def due(self, advisory_id: str, opened: int) -> int:
        return fix_by(opened, self.advisories[advisory_id]["severity"])

    def exposures(self) -> list[dict]:
        rows = []
        for deployment_id in sorted(self.open):
            for advisory_id in sorted(self.open[deployment_id]):
                e = self.open[deployment_id][advisory_id]
                a = self.advisories[advisory_id]
                due = self.due(advisory_id, e["opened_day"])
                rows.append({"deployment_id": deployment_id, "advisory_id": advisory_id,
                             "package": e["package"], "version": e["version"],
                             "opened_day": e["opened_day"], "fix_by": due,
                             "exploited": a["exploited_day"] is not None,
                             "overdue": self.highest > due})
        return rows

    def weight_of(self, deployment_id: str, advisory_id: str, day: int) -> int:
        e = self.open[deployment_id][advisory_id]
        a = self.advisories[advisory_id]
        return weight(self.deployments[deployment_id]["criticality"], a["severity"],
                      a["exploited_day"], day, self.due(advisory_id, e["opened_day"]))

    def summary(self) -> dict:
        rows = self.exposures()
        return {"day": self.highest, "open_exposures": len(rows),
                "overdue": sum(r["overdue"] for r in rows),
                "exploited_open": sum(r["exploited"] for r in rows),
                "risk": sum(self.weight_of(r["deployment_id"], r["advisory_id"], self.highest)
                            for r in rows)}

    def record(self, deployment_id: str) -> dict:
        d = self.deployments[deployment_id]
        return {"deployment_id": deployment_id, "team_id": d["team_id"],
                "criticality": d["criticality"], "windows": d["windows"],
                "packages": [{"package": p, "version": v}
                             for p, v in sorted(self.reported[deployment_id].items())],
                "last_scan_day": self.last_scan[deployment_id]}

    # --- plans (sections 1, 10, 14)
    def windowed(self, deployment_id: str, day: int) -> bool:
        return day % 7 in self.deployments[deployment_id]["windows"]

    def closers(self, advisory_id: str, package: str, running: str) -> list[str]:
        """Released versions newer than `running` outside every range, oldest first."""
        ranges = self.advisories[advisory_id]["ranges"]
        newer = [v for v in self.releases.get(package, ()) if vkey(v) > vkey(running)
                 and not inside(v, ranges)]
        return sorted(newer, key=vkey)

    def policy(self, day: int, slots: int) -> list[dict]:
        """The starting policy of section 14."""
        candidates = []
        for deployment_id, held in self.open.items():
            if not self.windowed(deployment_id, day):
                continue
            for advisory_id, e in held.items():
                closing = self.closers(advisory_id, e["package"], e["version"])
                if closing:
                    candidates.append((-self.weight_of(deployment_id, advisory_id, day),
                                       deployment_id, advisory_id, e["package"], closing[0]))
        candidates.sort()
        plan, used = [], set()
        for _, deployment_id, _, package, version in candidates:
            if len(plan) >= slots:
                break
            if (deployment_id, package) not in used:
                used.add((deployment_id, package))
                plan.append({"deployment_id": deployment_id, "package": package,
                             "version": version})
        return plan

    def violations(self, day: int, slots: int, upgrades) -> list[str]:
        """Rules 3 and 4 of section 1 for a plan; an empty list when it follows them."""
        problems, done = [], set()
        if not isinstance(upgrades, list):
            return ["upgrades is not a list"]
        for u in upgrades:
            if not isinstance(u, dict) or not {"deployment_id", "package", "version"} <= set(u):
                problems.append(f"not an upgrade: {u}")
                continue
            d, p, v = u["deployment_id"], u["package"], u["version"]
            if d not in self.deployments:
                problems.append(f"unknown deployment {d}")
                continue
            if not self.windowed(d, day):
                problems.append(f"{d} is outside its windows on day {day}")
            running = self.reported[d].get(p)
            if running is None:
                problems.append(f"{d} does not run {p}")
                continue
            if v not in self.releases.get(p, ()) or not vkey(v) > vkey(running):
                problems.append(f"{p} {v} is not a released version newer than {running}")
            if (d, p) in done:
                problems.append(f"{d} {p} upgraded twice")
            done.add((d, p))
        if len(upgrades) > slots:
            problems.append(f"{len(upgrades)} upgrades for {slots} slots")
        if len(upgrades) < slots:
            for d, held in self.open.items():
                if not self.windowed(d, day):
                    continue
                for advisory_id, e in held.items():
                    if (d, e["package"]) not in done and \
                            self.closers(advisory_id, e["package"], e["version"]):
                        problems.append(f"{len(upgrades)} of {slots} slots used while "
                                        f"{d} {e['package']} could close {advisory_id}")
        return problems
