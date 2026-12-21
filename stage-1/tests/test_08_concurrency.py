"""Spec sections 1, 2, 12: simultaneous requests (up to 50 in flight, 1 s each).

Requirement groups:
  R2.load      50 requests in flight are all answered inside the limit
  R1.atomic    exactly one of several identical creations wins; the rest are the 409 of the spec
  R12.race     simultaneous requests with one key get one response
  R3.days      the highest day equals the highest accepted day whatever the order
  R8.scan      a scan replaces the list as a whole, never half of it
"""
from __future__ import annotations

import concurrent.futures as cf
import collections
import random
import threading

from api import error, new_key, ok


class Pool:
    """Run callables on up to 50 threads, each thread with its own connection pool."""

    def __init__(self, make_api, workers=50):
        self.make_api, self.workers = make_api, workers
        self.local = threading.local()

    def api(self):
        if not hasattr(self.local, "api"):
            self.local.api = self.make_api(1.0)
        return self.local.api

    def run(self, jobs):
        """`jobs` are callables taking an Api. All start together; returns their results."""
        barrier = threading.Barrier(min(len(jobs), self.workers))

        def go(job):
            api = self.api()
            try:
                barrier.wait(timeout=5)
            except threading.BrokenBarrierError:
                pass
            return job(api)

        with cf.ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(go, jobs))


def statuses(results):
    return collections.Counter(r.status_code for r in results)


def test_fifty_simultaneous_reads(fleet, make_api):
    fleet.exposed()
    pool = Pool(make_api)
    paths = ["/summary", "/exposures", "/deployments/d1", "/advisories/A1"] * 13
    results = pool.run([lambda api, p=p: api.get(p, token=fleet.ops) for p in paths[:50]])
    assert statuses(results) == {200: 50}
    health = pool.run([lambda api: api.get("/health") for _ in range(50)])
    assert statuses(health) == {200: 50}


def test_fifty_simultaneous_distinct_writes_all_succeed(fleet, make_api):
    pool = Pool(make_api)
    results = pool.run([lambda api, i=i: api.post(
        "/releases", {"package": "libz", "version": f"1.{i}.0", "day": 0}, token=fleet.feed)
        for i in range(50)])
    assert statuses(results) == {201: 50}
    for i in (0, 25, 49):
        error(fleet.release("libz", f"1.{i}.0", 0), 409, "already_released")


def test_one_release_wins_when_many_race_with_different_keys(fleet, make_api):
    pool = Pool(make_api)
    results = pool.run([lambda api: api.post(
        "/releases", {"package": "libz", "version": "1.0.0", "day": 0}, token=fleet.feed)
        for _ in range(50)])
    assert statuses(results) == {201: 1, 409: 49}
    for r in results:
        if r.status_code == 409:
            assert r.json()["error"]["code"] == "already_released"


def test_one_advisory_flag_and_plan_win_when_many_race(fleet, make_api):
    pool = Pool(make_api)
    results = pool.run([lambda api: api.post(
        "/advisories", {"advisory_id": "A1", "package": "libz", "day": 0, "severity": 5,
                        "likelihood": 5, "ranges": [{"introduced": None, "fixed": None}]},
        token=fleet.feed) for _ in range(30)])
    assert statuses(results) == {201: 1, 409: 29}
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {
        "already_exists"}
    results = pool.run([lambda api: api.post("/advisories/A1/exploited", {"day": 1},
                                             token=fleet.feed) for _ in range(30)])
    assert statuses(results) == {200: 1, 409: 29}
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {
        "already_exploited"}
    results = pool.run([lambda api: api.post("/plans", {"day": 2, "slots": 3}, token=fleet.ops)
                        for _ in range(30)])
    assert statuses(results) == {201: 1, 409: 29}
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {
        "already_planned"}


def test_only_one_of_many_tokens_requests_for_the_same_token_wins(fleet, make_api):
    pool = Pool(make_api)
    results = pool.run([lambda api, i=i: api.post(
        "/tokens", {"team_id": f"t{1 + i % 2}", "token": "shared-new", "day": 0},
        token=fleet.ops) for i in range(20)])
    assert statuses(results) == {200: 1, 409: 19}
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {"token_taken"}


def test_simultaneous_requests_with_one_key_get_one_response(fleet, make_api):
    fleet.libz(("1.0.0",))
    pool = Pool(make_api)
    key = new_key()
    results = pool.run([lambda api: api.post(
        "/deployments/d1/scans", {"day": 0, "packages": [{"package": "libz",
                                                          "version": "1.0.0"}]},
        token=fleet.scanner, key=key) for _ in range(40)])
    assert statuses(results) == {200: 40}
    assert len({r.text for r in results}) == 1
    key = new_key()
    results = pool.run([lambda api: api.post(
        "/releases", {"package": "libq", "version": "1.0.0", "day": 0}, token=fleet.feed,
        key=key) for _ in range(40)])
    assert statuses(results) == {201: 40}
    assert len({r.text for r in results}) == 1
    error(fleet.release("libq", "1.0.0", 0), 409, "already_released")


def test_simultaneous_requests_with_one_key_and_two_bodies(fleet, make_api):
    pool = Pool(make_api)
    key = new_key()
    results = pool.run([lambda api, i=i: api.post(
        "/releases", {"package": "libz", "version": f"1.{i % 2}.0", "day": 0}, token=fleet.feed,
        key=key) for i in range(40)])
    count = statuses(results)
    assert set(count) == {201, 409} and count[201] >= 1
    assert {r.json()["error"]["code"] for r in results if r.status_code == 409} == {
        "idempotency_key_reuse"}
    created = {r.json()["release"]["version"] for r in results if r.status_code == 201}
    assert len(created) == 1


def test_highest_day_is_the_highest_accepted_day_whatever_the_order(fleet, make_api):
    pool = Pool(make_api)
    days = list(range(1, 41))
    random.Random(7).shuffle(days)
    results = pool.run([lambda api, d=d: (d, api.post(
        "/releases", {"package": "libz", "version": f"1.{d}.0", "day": d}, token=fleet.feed))
        for d in days])
    accepted = [d for d, r in results if r.status_code == 201]
    refused = [(d, r) for d, r in results if r.status_code != 201]
    for d, r in refused:
        error(r, 409, "stale_time")
    assert accepted and max(accepted) == fleet.summary()["day"]
    assert all(d < max(accepted) for d, _ in refused)
    # stale only ever refuses days lower than an accepted one
    assert 40 in accepted


def test_a_scan_is_replaced_as_a_whole(fleet, make_api):
    names = [f"p{i}" for i in range(6)]
    for n in names:
        ok(fleet.release(n, "1.0.0", 0), 201)
        ok(fleet.release(n, "1.1.0", 0), 201)
    versions = ["1.0.0", "1.1.0"]
    bodies = [[{"package": n, "version": versions[(i + j) % 2]} for j, n in enumerate(names)]
              for i in range(2)]
    stop = threading.Event()
    torn = []

    def reader(api):
        while not stop.is_set():
            got = api.get("/deployments/d1", token=fleet.ops).json()["deployment"]["packages"]
            if got and got not in bodies:
                torn.append(got)
        return None

    pool = Pool(make_api, workers=50)
    writers = [lambda api, i=i: api.post(
        "/deployments/d1/scans", {"day": 1, "packages": bodies[i % 2]}, token=fleet.scanner)
        for i in range(40)]
    with cf.ThreadPoolExecutor(8) as rpool:
        futs = [rpool.submit(reader, make_api(1.0)) for _ in range(8)]
        results = pool.run(writers)
        stop.set()
        for f in futs:
            f.result()
    assert statuses(results) == {200: 40}
    assert torn == []
    assert fleet.deployment("d1")["packages"] in bodies


def test_exposures_after_simultaneous_scans_and_advisories_match_the_final_state(
        fleet, make_api):
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        ok(fleet.release("libz", v, 0), 201)
    pool = Pool(make_api)
    jobs = []
    for i in range(10):
        jobs.append(lambda api, i=i: api.post(
            "/advisories", {"advisory_id": f"A{i}", "package": "libz", "day": 5, "severity": 50,
                            "likelihood": 5,
                            "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}]},
            token=fleet.feed))
    for d in ("d1", "d2", "d3"):
        for v in ("1.0.0", "1.1.0", "1.2.0"):
            jobs.append(lambda api, d=d, v=v: api.post(
                f"/deployments/{d}/scans", {"day": 5, "packages": [{"package": "libz",
                                                                    "version": v}]},
                token=fleet.scanner))
    random.Random(3).shuffle(jobs)
    results = pool.run(jobs)
    assert all(r.status_code in (200, 201) for r in results), [r.text for r in results
                                                               if r.status_code >= 400][:3]
    rows = fleet.all_exposures()
    running = {d: fleet.deployment(d)["packages"][0]["version"] for d in ("d1", "d2", "d3")}
    want = sorted((d, f"A{i}") for d, v in running.items() if v != "1.2.0" for i in range(10))
    assert [(r["deployment_id"], r["advisory_id"]) for r in rows] == want
    assert {r["opened_day"] for r in rows} == {5} or not rows
    assert {r["version"] for r in rows if r["deployment_id"] == "d1"} <= {"1.0.0", "1.1.0"}


def test_a_slow_reader_does_not_block_writers(fleet, make_api):
    """One request in flight must not make the others wait: writes continue while 40 large
    reads run."""
    pool = Pool(make_api)
    jobs = [lambda api: api.get("/exposures", token=fleet.ops, params={"limit": 500})
            for _ in range(25)]
    jobs += [lambda api, i=i: api.post(
        "/releases", {"package": "libw", "version": f"1.{i}.0", "day": 0}, token=fleet.feed)
        for i in range(25)]
    results = pool.run(jobs)
    assert all(r.status_code in (200, 201) for r in results)
