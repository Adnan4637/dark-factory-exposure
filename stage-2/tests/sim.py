"""A seeded quarter generator and a runner that plays it day by day, written from spec sections
1, 8, 9, 10, 11 and 14. Independent of the shipped simulator.

`Runner(quarter, api)` plays a quarter against a service and checks every answer against the
model (`model.py`); `Runner(quarter, None)` plays it with the section 14 policy planning,
which gives the loss a plan must beat. Both count the quarter's loss the same way (section 11):
the sum, over days, of the weights of the exposures that hold once the day's plan has been
carried out.
"""
from __future__ import annotations

import math
import random

from model import Model, inside, vkey, weight, fix_by
from api import ok


# --- the quarter ----------------------------------------------------------------------------

def bump(v: str, rng: random.Random) -> str:
    major, minor, patch = vkey(v)
    roll = rng.random()
    if roll < 0.05:
        return f"{major + 1}.0.0"
    if roll < 0.30:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def windows_of(rng: random.Random) -> list[int]:
    roll = rng.random()
    if roll < 0.4:
        return [rng.randrange(7)]
    if roll < 0.8:
        return sorted(rng.sample(range(7), 2))
    return list(range(7))


def make_quarter(seed: int, deployments: int = 40, teams: int = 5, packages: int = 25,
                 advisories: int = 150, days: int = 60, history: tuple = (5, 11),
                 installs: tuple = (4, 10), slots: tuple | None = None,
                 token_share: float = 0.08, change_share: float = 0.005,
                 deploy_share: float = 0.03) -> dict:
    """A reproducible quarter. `slots` is (weekday, weekend) slots a day; by default scarce or
    ample according to the seed."""
    rng = random.Random(f"quarter:{seed}")
    tokens = random.Random(f"tokens:{seed}")
    if slots is None:
        base = rng.choice((2, 3, 5, 8, 14))
        slots = (base * 3, base)

    def token() -> str:
        return f"{tokens.getrandbits(128):032x}"

    team_ids = [f"t{i + 1:02}" for i in range(teams)]
    reset = {"teams": [{"team_id": t, "token": token()} for t in team_ids],
             "deployments": [{"deployment_id": f"d{i + 1:03}", "team_id": rng.choice(team_ids),
                              "criticality": rng.randint(1, 5), "windows": windows_of(rng)}
                             for i in range(deployments)],
             "feed_token": token(), "scanner_token": token(), "ops_token": token()}
    names = [f"lib{i + 1:03}" for i in range(packages)]
    popularity = [1 / (rank + 2) for rank in range(packages)]
    past = {n: ["1.0.0"] for n in names}
    out = [{"day": d, "releases": [], "advisories": [], "exploited": [], "deploys": {},
            "changes": [], "tokens": [], "slots": slots[0] if d % 7 < 5 else slots[1]}
           for d in range(days)]

    def release(day, name, v):
        past[name].append(v)
        out[day]["releases"].append({"package": name, "version": v, "day": day})

    for n in names:
        out[0]["releases"].append({"package": n, "version": "1.0.0", "day": 0})
        for _ in range(rng.randint(*history)):
            release(0, n, bump(past[n][-1], rng))
    initial = {}
    for dep in reset["deployments"]:
        chosen = set()
        for _ in range(rng.randint(*installs)):
            chosen.add(rng.choices(names, weights=popularity)[0])
        initial[dep["deployment_id"]] = {
            n: past[n][max(0, len(past[n]) - 1 - min(int(rng.expovariate(0.5)), 20))]
            for n in sorted(chosen)}
    running = {d: dict(p) for d, p in initial.items()}
    when = sorted(rng.randrange(days) for _ in range(advisories))
    pending: dict[str, int] = {}
    fixes: dict[int, list] = {}
    number = 0
    key = f"flags:{seed}"
    for day in range(days):
        ev = out[day]
        for name, v in fixes.pop(day, []):
            release(day, name, v)
            pending.pop(name, None)
        if day:
            for _ in range(rng.choice((0, 1, 1, 2))):
                name = rng.choices(names, weights=popularity)[0]
                if name not in pending:
                    release(day, name, bump(past[name][-1], rng))
            for dep in reset["deployments"]:
                if rng.random() < change_share:
                    change, kind = {"deployment_id": dep["deployment_id"]}, rng.random()
                    if kind < 0.7:
                        change["criticality"] = rng.randint(1, 5)
                    if kind >= 0.4:
                        change["windows"] = windows_of(rng)
                    ev["changes"].append(change)
            if tokens.random() < token_share:
                who = tokens.choice(["feed", "scanner", *team_ids])
                ev["tokens"].append({**({"role": who} if who in ("feed", "scanner")
                                        else {"team_id": who}), "token": token()})
            for dep_id, pk in running.items():
                change, roll = {}, rng.random()
                if roll < deploy_share and pk:
                    name = rng.choice(sorted(pk))
                    newer = [v for v in past[name] if vkey(v) > vkey(pk[name])]
                    if newer:
                        change[name] = newer[-1] if rng.random() < 0.6 else rng.choice(newer)
                elif roll < deploy_share + 0.003 and pk:
                    name = rng.choice(sorted(pk))
                    older = [v for v in past[name] if vkey(v) < vkey(pk[name])]
                    if older:
                        change[name] = rng.choice(older)
                elif roll < deploy_share + 0.008:
                    name = rng.choices(names, weights=popularity)[0]
                    if name not in pk and len(pk) < 30:
                        change[name] = past[name][-1]
                elif roll < deploy_share + 0.013 and len(pk) > 1:
                    change[rng.choice(sorted(pk))] = None
                if change:
                    for name, v in change.items():
                        if v is None:
                            pk.pop(name)
                        else:
                            pk[name] = v
                    ev["deploys"][dep_id] = change
        while number < advisories and when[number] == day:
            number += 1
            name = rng.choices(names, weights=popularity)[0]
            released = past[name]
            lo = rng.randrange(max(1, len(released) - 2))
            if rng.random() < 0.7 or name in pending or day + 1 >= days:
                fixed = released[rng.randrange(lo + 1, len(released))] \
                    if len(released) > lo + 1 else None
            else:
                major, minor, patch = vkey(released[-1])
                fixed = f"{major}.{minor}.{patch + 1}"
                at = min(days - 1, day + rng.randint(1, 3))
                pending[name] = at
                fixes.setdefault(at, []).append((name, fixed))
            severity = rng.choices(((90, 100), (70, 89), (40, 69), (5, 39)),
                                   weights=(15, 35, 35, 15))[0]
            likelihood = rng.randint(300, 900) if rng.random() < 0.1 else rng.randint(1, 100)
            advisory = {"advisory_id": f"ADV-{number:04}", "package": name,
                        "ranges": [{"introduced": released[lo], "fixed": fixed}],
                        "severity": rng.randint(*severity), "likelihood": likelihood, "day": day}
            ev["advisories"].append(advisory)
            draw = random.Random(f"{key}:{advisory['advisory_id']}")
            if draw.random() < likelihood / 1000:
                flagged = day + 1 + math.floor(-math.log(1 - draw.random()) * 10)
                if flagged < days:
                    out[flagged]["exploited"].append(advisory["advisory_id"])
    return {"reset": reset, "initial": initial, "days": out}


# --- the runner -----------------------------------------------------------------------------

class Mismatch(AssertionError):
    """The service said something the model does not."""


class Runner:
    def __init__(self, quarter: dict, api=None, check_every: int = 1, rng_seed: int = 0):
        self.q, self.api = quarter, api
        reset = quarter["reset"]
        self.model = Model(reset)
        self.feed, self.scanner, self.ops = (reset[f"{r}_token"] for r in
                                             ("feed", "scanner", "ops"))
        self.team = {t["team_id"]: t["token"] for t in reset["teams"]}
        self.truth = {d: dict(quarter["initial"].get(d, {})) for d in self.model.deployments}
        self.began: dict = {}
        self.loss = 0
        self.day = 0
        self.check_every = check_every
        self.rng = random.Random(rng_seed)
        self.plans: list[tuple] = []
        self.requests = 0
        if api is not None:
            import httpx
            resp = httpx.post(f"{api.base_url}/_test/reset", json=reset, timeout=10)
            assert resp.status_code == 204, f"reset -> {resp.status_code} {resp.text[:200]}"

    # --- requests
    def send(self, token, path, body, expect):
        if self.api is None:
            return {}
        self.requests += 1
        resp = self.api.post(path, body, token=token)
        if resp.status_code != expect:
            raise Mismatch(f"day {self.day}: POST {path} {str(body)[:150]} -> "
                           f"{resp.status_code} {resp.text[:200]}")
        return resp.json()

    # --- one day
    def step(self) -> None:
        ev, day, m = self.q["days"][self.day], self.day, self.model
        for given in ev["tokens"]:
            self.send(self.ops, "/tokens", {**given, "day": day}, 200)
            if "role" in given:
                setattr(self, given["role"], given["token"])
            else:
                self.team[given["team_id"]] = given["token"]
        for r in ev["releases"]:
            self.send(self.feed, "/releases", r, 201)
            m.release(r["package"], r["version"], day)
        for a in ev["advisories"]:
            self.send(self.feed, "/advisories", a, 201)
            m.advise(a)
        for advisory_id in ev["exploited"]:
            self.send(self.feed, f"/advisories/{advisory_id}/exploited", {"day": day}, 200)
            m.exploited(advisory_id, day)
        for change in ev["changes"]:
            fields = {k: v for k, v in change.items() if k != "deployment_id"}
            self.send(self.ops, f"/deployments/{change['deployment_id']}/changes",
                      {"day": day, **fields}, 200)
            m.change(change["deployment_id"], day, **fields)
        for dep_id, change in ev["deploys"].items():
            for name, v in change.items():
                if v is None:
                    self.truth[dep_id].pop(name, None)
                else:
                    self.truth[dep_id][name] = v
        for dep_id, running in self.truth.items():
            if running != m.reported[dep_id]:
                packages = [{"package": p, "version": v} for p, v in sorted(running.items())]
                self.send(self.scanner, f"/deployments/{dep_id}/scans",
                          {"day": day, "packages": packages}, 200)
                m.scan(dep_id, day, running)
        self.plan(ev["slots"])
        if self.api is not None and (day % self.check_every == 0 or day == len(self.q["days"]) - 1):
            self.compare()
        held = [(d, a) for d, running in self.truth.items() for a in self.holding(running)]
        self.began = {pair: self.began.get(pair, day) for pair in held}
        for d, a in held:
            adv = m.advisories[a]
            self.loss += weight(m.deployments[d]["criticality"], adv["severity"],
                                adv["exploited_day"], day, fix_by(self.began[(d, a)],
                                                                  adv["severity"]))
        self.day += 1

    def holding(self, running: dict) -> list:
        out = []
        for package, version in running.items():
            for advisory_id in self.model.by_package.get(package, ()):
                if inside(version, self.model.advisories[advisory_id]["ranges"]):
                    out.append(advisory_id)
        return out

    def holding_of(self, dep_id):
        return [(dep_id, a) for a in self.holding(self.truth[dep_id])]

    def plan(self, slots: int) -> None:
        day, m = self.day, self.model
        if self.api is None:
            upgrades = m.policy(day, slots)
        else:
            body = self.send(self.ops, "/plans", {"day": day, "slots": slots}, 201)
            plan = body.get("plan") if isinstance(body, dict) else None
            if not isinstance(plan, dict) or plan.get("day") != day or \
                    plan.get("slots") != slots or not isinstance(plan.get("upgrades"), list):
                raise Mismatch(f"day {day}: a plan must echo its day and slots: {body}")
            upgrades = plan["upgrades"]
            problems = m.violations(day, slots, upgrades)
            if problems:
                raise Mismatch(f"day {day}: plan breaks the rules: {problems[:3]}")
        m.planned(day)
        self.plans.append((day, slots, len(upgrades)))
        for u in upgrades:
            self.truth[u["deployment_id"]][u["package"]] = u["version"]

    # --- comparison
    def compare(self) -> None:
        m, api = self.model, self.api
        want = m.exposures()
        got, after = [], None
        limit = self.rng.choice((3, 17, 100, 500))
        while True:
            params = {"limit": limit, **({"after": after} if after else {})}
            body = ok(api.get("/exposures", token=self.ops, params=params)).json()
            got += body["exposures"]
            if not body["has_more"]:
                break
            last = body["exposures"][-1]
            after = f"{last['deployment_id']}/{last['advisory_id']}"
        got = [{k: row.get(k, "(missing)") for k in want[0]} for row in got] if want else got
        if got != want:
            extra = [r for r in got if r not in want][:2]
            missing = [r for r in want if r not in got][:2]
            raise Mismatch(f"day {self.day}: exposures differ ({len(got)} listed, {len(want)} "
                           f"expected); listed only {extra}; expected only {missing}")
        summary = ok(api.get("/summary", token=self.ops)).json()
        expect = m.summary()
        if {k: summary.get(k) for k in expect} != expect:
            raise Mismatch(f"day {self.day}: summary {summary}, expected {expect}")
        if self.day % 5 == 0:
            team_id = self.rng.choice(sorted(self.team))
            mine = [r for r in want
                    if m.deployments[r["deployment_id"]]["team_id"] == team_id]
            body = ok(api.get("/exposures", token=self.team[team_id],
                              params={"limit": 500})).json()
            rows = [{k: r.get(k, "(missing)") for k in want[0]} for r in body["exposures"]] \
                if want else body["exposures"]
            if len(mine) <= 500 and rows != mine:
                raise Mismatch(f"day {self.day}: {team_id} sees {len(rows)} exposures, "
                               f"expected {len(mine)}")
        if self.day % 7 == 0:
            for dep_id in self.model.deployments:
                record = ok(api.get(f"/deployments/{dep_id}", token=self.ops)).json()["deployment"]
                expected = m.record(dep_id)
                if {k: record.get(k) for k in expected} != expected:
                    raise Mismatch(f"day {self.day}: deployment {dep_id} is {record}, "
                                   f"expected {expected}")

    def play(self) -> int:
        while self.day < len(self.q["days"]):
            self.step()
        return self.loss


def quarter_for(seed: int) -> dict:
    """A quarter whose size and slot scarcity depend on the seed, so a set of seeds covers
    small and large fleets and scarce and ample slots."""
    rng = random.Random(f"shape:{seed}")
    return make_quarter(seed, deployments=rng.choice((20, 40, 80)), teams=rng.choice((3, 5, 8)),
                        packages=rng.choice((15, 25, 40)), advisories=rng.choice((80, 150, 250)),
                        days=rng.choice((45, 60, 90)))
