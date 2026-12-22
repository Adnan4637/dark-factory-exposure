"""A seeded quarter for stage 2 (ecosystems, versions written several ways, yanks, freezes, token
rotation) and a runner that plays it day by day against a service, checking every answer against
`model2`. Written from the stage 1 and stage 2 specs; independent of the shipped `world_2`.

`Runner2(quarter, fleet)` plays against a service; `Runner2(quarter, None)` plays the same
quarter with the starting policy of stage 2 doing the planning, which gives the loss to beat.
Loss is the sum, over days, of the weights of the exposures that hold once the day's plan has
been carried out (stage 1 section 11).
"""
from __future__ import annotations

import math
import random

from api import ok
from model2 import Model, fix_by, weight
from versions2 import inside, order

ECOSYSTEMS = ("plain", "wren", "heron", "crane")


# --- ways of writing a version ---------------------------------------------------------------

def spell(eco: str, tick: tuple, rng: random.Random) -> str:
    """One of the ways `eco` writes the version `tick` = (major, minor, patch)."""
    major, minor, patch = tick
    if eco == "plain":
        return f"{major}.{minor}.{patch}"
    if eco == "wren":
        base = f"{major}.{minor}.{patch}"
        return base if rng.random() < 0.7 else f"{base}+b{rng.randint(1, 99)}"
    if eco == "heron":
        core = f"{major}.{minor}" if patch == 0 else f"{major}.{minor}.{patch}"
        choice = rng.random()
        if choice < 0.55:
            return core
        if choice < 0.75:
            return f"0!{core}"
        if choice < 0.9:
            return f"{core}.0"
        return f"{major}.{minor}.{patch}.0.0"
    base = f"{major}.{minor}"
    revision = rng.choice((str(patch), f"0{patch}", f"00{patch}"))
    if patch == 0 and rng.random() < 0.5:
        return base if rng.random() < 0.5 else f"{base}-0"
    choice = rng.random()
    return f"{base}-{revision}" if choice < 0.6 else f"{rng.randint(0, 0)}:{base}-{revision}"


def bump(tick: tuple, rng: random.Random) -> tuple:
    major, minor, patch = tick
    roll = rng.random()
    if roll < 0.05:
        return (major + 1, 0, 0)
    if roll < 0.30:
        return (major, minor + 1, 0)
    return (major, minor, patch + 1)


def windows_of(rng: random.Random) -> list[int]:
    roll = rng.random()
    if roll < 0.4:
        return [rng.randrange(7)]
    if roll < 0.8:
        return sorted(rng.sample(range(7), 2))
    return list(range(7))


def make_quarter(seed: int, deployments: int = 30, teams: int = 4, packages: int = 6,
                 advisories: int = 100, days: int = 50, history: tuple = (3, 7),
                 installs: tuple = (3, 9), slots: tuple | None = None, token_share: float = 0.08,
                 change_share: float = 0.005, deploy_share: float = 0.03,
                 yank_share: float = 0.12, freeze_share: float = 0.01) -> dict:
    rng = random.Random(f"quarter2:{seed}")
    tokens = random.Random(f"tokens2:{seed}")
    spelling = random.Random(f"spelling2:{seed}")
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
    keys = [(eco, f"lib{i + 1:02}") for eco in ECOSYSTEMS for i in range(packages)]
    popularity = [1 / (rank + 2) for rank in range(len(keys))]
    rng.shuffle(keys)
    past: dict[tuple, list] = {k: [(1, 0, 0)] for k in keys}        # ticks, ascending
    text: dict[tuple, dict] = {k: {} for k in keys}                 # tick -> the text released
    yanked: dict[tuple, set] = {k: set() for k in keys}
    out = [{"day": d, "releases": [], "advisories": [], "exploited": [], "deploys": {},
            "changes": [], "tokens": [], "yanks": [], "freezes": [],
            "slots": slots[0] if d % 7 < 5 else slots[1]} for d in range(days)]

    def release(day, key, tick):
        if tick not in past[key]:
            past[key].append(tick)
        written = spell(key[0], tick, spelling)
        text[key][tick] = written
        entry = {"ecosystem": key[0], "package": key[1], "version": written, "day": day}
        out[day]["releases"].append(entry)

    for key in keys:
        text[key][(1, 0, 0)] = spell(key[0], (1, 0, 0), spelling)
        out[0]["releases"].append({"ecosystem": key[0], "package": key[1],
                                   "version": text[key][(1, 0, 0)], "day": 0})
        for _ in range(rng.randint(*history)):
            release(0, key, bump(past[key][-1], rng))

    initial = {}
    for dep in reset["deployments"]:
        chosen = set()
        for _ in range(rng.randint(*installs)):
            chosen.add(rng.choices(range(len(keys)), weights=popularity)[0])
        initial[dep["deployment_id"]] = {
            keys[i]: past[keys[i]][max(0, len(past[keys[i]]) - 1 - min(int(rng.expovariate(0.5)),
                                                                        20))]
            for i in sorted(chosen)}
    running = {d: dict(p) for d, p in initial.items()}
    when = sorted(rng.randrange(days) for _ in range(advisories))
    pending: dict[tuple, int] = {}
    fixes: dict[int, list] = {}
    number = 0
    flags = f"flags2:{seed}"
    for day in range(days):
        ev = out[day]
        for key, tick in fixes.pop(day, []):
            release(day, key, tick)
            pending.pop(key, None)
        if day:
            for _ in range(rng.choice((0, 1, 1, 2))):
                key = rng.choices(keys, weights=popularity)[0]
                if key not in pending:
                    release(day, key, bump(past[key][-1], rng))
            for dep in reset["deployments"]:
                if rng.random() < change_share:
                    change, kind = {"deployment_id": dep["deployment_id"]}, rng.random()
                    if kind < 0.7:
                        change["criticality"] = rng.randint(1, 5)
                    if kind >= 0.4:
                        change["windows"] = windows_of(rng)
                    ev["changes"].append(change)
                if rng.random() < freeze_share:
                    start = day + rng.randint(0, 3)
                    ev["freezes"].append({"deployment_id": dep["deployment_id"], "from": start,
                                          "until": start + rng.randint(0, 6),
                                          "as_team": rng.random() < 0.5})
            if tokens.random() < token_share:
                who = tokens.choice(["feed", "scanner", *team_ids])
                ev["tokens"].append({**({"role": who} if who in ("feed", "scanner")
                                        else {"team_id": who}), "token": token()})
            if rng.random() < yank_share * 3:
                key = rng.choice(keys)
                options = [t for t in past[key][:-1] if t not in yanked[key]
                           and t in text[key] and not any(
                               r["ecosystem"] == key[0] and r["package"] == key[1]
                               and r["day"] == day for r in ev["releases"])]
                if options:
                    tick = rng.choice(options)
                    yanked[key].add(tick)
                    ev["yanks"].append({"ecosystem": key[0], "package": key[1],
                                        "version": spell(key[0], tick, spelling)})
            for dep_id, pk in running.items():
                change, roll = {}, rng.random()
                if roll < deploy_share and pk:
                    key = rng.choice(sorted(pk))
                    newer = [t for t in past[key] if t > pk[key] and t in text[key]]
                    if newer:
                        change[key] = newer[-1] if rng.random() < 0.6 else rng.choice(newer)
                elif roll < deploy_share + 0.003 and pk:
                    key = rng.choice(sorted(pk))
                    older = [t for t in past[key] if t < pk[key] and t in text[key]]
                    if older:
                        change[key] = rng.choice(older)
                elif roll < deploy_share + 0.008:
                    key = rng.choices(keys, weights=popularity)[0]
                    if key not in pk and len(pk) < 30:
                        change[key] = past[key][-1]
                elif roll < deploy_share + 0.013 and len(pk) > 1:
                    change[rng.choice(sorted(pk))] = None
                if change:
                    for key, t in change.items():
                        if t is None:
                            pk.pop(key)
                        else:
                            pk[key] = t
                    ev["deploys"][dep_id] = change
        while number < advisories and when[number] == day:
            number += 1
            key = rng.choices(keys, weights=popularity)[0]
            released = [t for t in past[key] if t in text[key]]
            lo = rng.randrange(max(1, len(released) - 2))
            if rng.random() < 0.7 or key in pending or day + 1 >= days:
                fixed = released[rng.randrange(lo + 1, len(released))] \
                    if len(released) > lo + 1 else None
            else:
                major, minor, patch = released[-1]
                fixed = (major, minor, patch + 1)
                at = min(days - 1, day + rng.randint(1, 3))
                pending[key] = at
                fixes.setdefault(at, []).append((key, fixed))
            ranges = [{"introduced": spell(key[0], released[lo], spelling),
                       "fixed": None if fixed is None else spell(key[0], fixed, spelling)}]
            if rng.random() < 0.15 and fixed is not None:        # a second range further up
                later = [t for t in released if t > fixed]
                if len(later) >= 2:
                    a, b = sorted(rng.sample(later, 2))
                    ranges.append({"introduced": spell(key[0], a, spelling),
                                   "fixed": spell(key[0], b, spelling)})
            severity = rng.choices(((90, 100), (70, 89), (40, 69), (5, 39)),
                                   weights=(15, 35, 35, 15))[0]
            likelihood = rng.randint(300, 900) if rng.random() < 0.1 else rng.randint(1, 100)
            advisory = {"advisory_id": f"ADV-{number:04}", "ecosystem": key[0],
                        "package": key[1], "ranges": ranges,
                        "severity": rng.randint(*severity), "likelihood": likelihood, "day": day}
            ev["advisories"].append(advisory)
            draw = random.Random(f"{flags}:{advisory['advisory_id']}")
            if draw.random() < likelihood / 1000:
                flagged = day + 1 + math.floor(-math.log(1 - draw.random()) * 10)
                if flagged < days:
                    out[flagged]["exploited"].append(advisory["advisory_id"])
    return {"reset": reset, "initial": initial, "days": out, "text": text}


def quarter_for(seed: int) -> dict:
    rng = random.Random(f"shape2:{seed}")
    return make_quarter(seed, deployments=rng.choice((16, 30, 50)), teams=rng.choice((3, 5)),
                        packages=rng.choice((4, 6, 9)), advisories=rng.choice((60, 100, 160)),
                        days=rng.choice((40, 50, 60)))


# --- the runner -----------------------------------------------------------------------------

class Mismatch(AssertionError):
    """The service said something the model does not."""


class Runner2:
    def __init__(self, quarter: dict, fleet=None, check_every: int = 1, rng_seed: int = 0):
        from conftest import Fleet            # the same calls as the tests make
        self.q, self.fleet = quarter, fleet
        reset = quarter["reset"]
        self.model = Model(reset)
        self.releases: dict[tuple, dict] = {}          # key -> {tick: text as released}
        self.tick_of: dict[tuple, dict] = {}           # key -> {order key: tick}
        self.truth = {d: dict(quarter["initial"].get(d, {})) for d in self.model.deployments}
        self.scanned: dict[str, dict] = {d: {} for d in self.model.deployments}
        self.began: dict = {}
        self.loss = 0
        self.day = 0
        self.check_every = check_every
        self.rng = random.Random(rng_seed)
        self.spelling = random.Random(f"scan-spelling:{rng_seed}")
        self.plans: list[tuple] = []
        self.requests = 0
        if fleet is not None:
            import httpx
            resp = httpx.post(f"{fleet.api.base_url}/_test/reset", json=reset, timeout=10)
            assert resp.status_code == 204, f"reset -> {resp.status_code} {resp.text[:200]}"
            self.fleet = Fleet(fleet.api, reset)
        self.feed, self.scanner, self.ops = (reset[f"{r}_token"] for r in
                                             ("feed", "scanner", "ops"))
        self.team = {t["team_id"]: t["token"] for t in reset["teams"]}

    # --- requests
    def send(self, token, path, body, expect):
        if self.fleet is None:
            return {}
        self.requests += 1
        resp = self.fleet.api.post(path, body, token=token)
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
            key = (r["ecosystem"], r["package"])
            self.send(self.feed, "/releases", self._release_body(r), 201)
            m.release(r["ecosystem"], r["package"], r["version"], day)
            self.releases.setdefault(key, {})[order(key[0], r["version"])] = r["version"]
        for a in ev["advisories"]:
            body = {k: v for k, v in a.items() if not (k == "ecosystem" and v == "plain")}
            self.send(self.feed, "/advisories", body, 201)
            m.advise(a)
        for advisory_id in ev["exploited"]:
            self.send(self.feed, f"/advisories/{advisory_id}/exploited", {"day": day}, 200)
            m.exploited(advisory_id, day)
        for y in ev["yanks"]:
            self.send(self.feed, "/yanks", self._release_body({**y, "day": day}), 200)
            m.yank(y["ecosystem"], y["package"], y["version"], day)
        for change in ev["changes"]:
            fields = {k: v for k, v in change.items() if k != "deployment_id"}
            self.send(self.ops, f"/deployments/{change['deployment_id']}/changes",
                      {"day": day, **fields}, 200)
            m.change(change["deployment_id"], day, **fields)
        for fr in ev["freezes"]:
            owner = m.deployments[fr["deployment_id"]]["team_id"]
            token = self.team[owner] if fr["as_team"] else self.ops
            self.send(token, "/freezes", {"deployment_id": fr["deployment_id"], "from": fr["from"],
                                          "until": fr["until"], "day": day}, 201)
            m.freeze(fr["deployment_id"], fr["from"], fr["until"], day)
        for dep_id, change in ev["deploys"].items():
            for key, tick in change.items():
                if tick is None:
                    self.truth[dep_id].pop(key, None)
                else:
                    self.truth[dep_id][key] = tick
        for dep_id, running in self.truth.items():
            if running != self.scanned[dep_id]:
                reported = {key: self._text(key, tick) for key, tick in sorted(running.items())}
                rows = [{"package": p, "version": v} if e == "plain"
                        else {"ecosystem": e, "package": p, "version": v}
                        for (e, p), v in reported.items()]
                self.send(self.scanner, f"/deployments/{dep_id}/scans",
                          {"day": day, "packages": rows}, 200)
                m.scan(dep_id, day, reported)
                self.scanned[dep_id] = dict(running)
        self.plan(ev["slots"])
        if self.fleet is not None and (day % self.check_every == 0
                                       or day == len(self.q["days"]) - 1):
            self.compare()
        held = [(d, a) for d, running in self.truth.items() for a in self.holding(d, running)]
        self.began = {pair: self.began.get(pair, day) for pair in held}
        for d, a in held:
            adv = m.advisories[a]
            self.loss += weight(m.deployments[d]["criticality"], adv["severity"],
                                adv["exploited_day"], day,
                                fix_by(self.began[(d, a)], adv["severity"]))
        self.day += 1

    @staticmethod
    def _release_body(r):
        body = {k: v for k, v in r.items() if k in ("package", "version", "day")}
        if r["ecosystem"] != "plain":
            body["ecosystem"] = r["ecosystem"]
        return body

    def _text(self, key, tick) -> str:
        """The version `tick` of `key`, written in a way of its own: another spelling of the
        release or the release's own text."""
        released = self.q["text"][key][tick]
        if self.spelling.random() < 0.5:
            return released
        again = spell(key[0], tick, self.spelling)
        return again if order(key[0], again) == order(key[0], released) else released

    def holding(self, dep_id, running: dict) -> list:
        out = []
        for key, tick in running.items():
            written = self.q["text"][key][tick]
            for advisory_id in self.model.by_package.get(key, ()):
                if inside(key[0], written, self.model.advisories[advisory_id]["ranges"]):
                    out.append(advisory_id)
        return out

    def plan(self, slots: int) -> None:
        day, m = self.day, self.model
        if self.fleet is None:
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
            key = (u["ecosystem"], u["package"])
            tick = next(t for t, written in self.q["text"][key].items()
                        if order(key[0], written) == order(key[0], u["version"]))
            self.truth[u["deployment_id"]][key] = tick

    # --- comparison
    def compare(self) -> None:
        from mirror import compare
        f, m = self.fleet, self.model
        try:
            compare(f, m)
            eco = self.rng.choice(("plain", "wren", "heron", "crane"))
            got = f.all_exposures(ecosystem=eco, limit=self.rng.choice((3, 17, 100, 500)))
            want = m.exposures(eco)
            keys = list(want[0]) if want else []
            got = [{k: r.get(k, "(missing)") for k in keys} for r in got] if want else got
            assert got == want, f"the {eco} filter lists {len(got)}, expected {len(want)}"
            if self.day % 5 == 0:
                team_id = self.rng.choice(sorted(self.team))
                mine = [r for r in m.exposures()
                        if m.deployments[r["deployment_id"]]["team_id"] == team_id]
                rows = f.all_exposures(token=self.team[team_id])
                keys = list(mine[0]) if mine else []
                rows = [{k: r.get(k, "(missing)") for k in keys} for r in rows] if mine else rows
                assert rows == mine, f"{team_id} sees {len(rows)} exposures, expected {len(mine)}"
        except AssertionError as problem:
            raise Mismatch(f"day {self.day}: {problem}") from None

    def play(self) -> int:
        while self.day < len(self.q["days"]):
            self.step()
        return self.loss
