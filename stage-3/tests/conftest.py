"""Fixtures for the stage 3 acceptance tests.

Configuration (command line or environment):
  --base-url / EXPOSURE_URL            where the service listens, e.g. http://127.0.0.1:18080
  EXPOSURE_RESTART_CMD                 a shell command that kills the container's process with
                                       SIGKILL and starts it again, e.g.
                                       `docker restart --signal KILL <container>`
  EXPOSURE_PREVIOUS_URL                a running stage-1 service (the accepted one), for the import
  EXPOSURE_PREVIOUS2_URL               a running stage-2 service (the accepted one), for the import
`run_tests.sh` builds the images, starts the containers and sets all four.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time

import httpx
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from api import Api, DEFAULT, LONG_LIMIT, new_key, ok  # noqa: E402


def pytest_addoption(parser):
    parser.addoption("--base-url", default=os.environ.get("EXPOSURE_URL"))
    parser.addoption("--previous-url", default=os.environ.get("EXPOSURE_PREVIOUS_URL"))
    parser.addoption("--previous2-url", default=os.environ.get("EXPOSURE_PREVIOUS2_URL"))


def pytest_configure(config):
    config.addinivalue_line("markers", "restarts: kills and restarts the service")
    config.addinivalue_line("markers", "volume: uses the largest data volume of spec section 2")
    config.addinivalue_line("markers", "quality: measures plans against the section 14 policy")
    config.addinivalue_line("markers", "browser: drives the dashboard in a browser")
    config.addinivalue_line("markers", "upgrade: needs the stage-1 or stage-2 service")
    config.addinivalue_line("markers", "legacy: a stage 1 check, run again on the stage 3 service")
    config.addinivalue_line("markers", "legacy2: a stage 2 check, run again on the stage 3 service")


LEGACY_FILES = ("test_01_", "test_02_", "test_03_", "test_04_", "test_05_", "test_06_", "test_07_",
                "test_08_", "test_09_", "test_10_")           # stage 1: also no "plain"
LEGACY_TWO = ("test_20_", "test_21_", "test_22_", "test_23_", "test_24_", "test_25_")


def pytest_collection_modifyitems(items):
    """The stage 1 checks, kept as the regression of stage 1's requirements, read the service
    through a client that drops `"ecosystem": "plain"` (see api.Api)."""
    for item in items:
        if item.path.name.startswith(LEGACY_FILES):
            item.add_marker(pytest.mark.legacy)
        elif item.path.name.startswith(LEGACY_TWO):
            item.add_marker(pytest.mark.legacy2)


def legacy_level(request) -> int:
    if request.node.get_closest_marker("legacy") is not None:
        return 1
    return 2 if request.node.get_closest_marker("legacy2") is not None else 0


@pytest.fixture(scope="session")
def base_url(request) -> str:
    url = request.config.getoption("--base-url")
    if not url:
        pytest.fail("--base-url (or EXPOSURE_URL) is required; run_tests.sh sets it")
    return url.rstrip("/")


@pytest.fixture
def anon(base_url, request):
    api = Api(base_url, legacy=legacy_level(request))
    yield api
    api.close()


@pytest.fixture
def make_api(base_url, request):
    """Factory for extra connection pools, e.g. one per thread."""
    made = []
    legacy = legacy_level(request)

    def _make(limit: float = 1.0) -> Api:
        made.append(Api(base_url, limit, legacy))
        return made[-1]

    yield _make
    for one in made:
        one.close()


def std_reset() -> dict:
    return {
        "teams": [{"team_id": "t1", "token": "t1-tok"}, {"team_id": "t2", "token": "t2-tok"}],
        "deployments": [
            {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
            {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [1, 4]},
            {"deployment_id": "d3", "team_id": "t1", "criticality": 1,
             "windows": [0, 1, 2, 3, 4, 5, 6]},
        ],
        "feed_token": "feed-tok", "scanner_token": "scan-tok", "ops_token": "ops-tok",
    }


class Fleet:
    """The service after a reset, with one call per kind of request. Every POST carries a fresh
    idempotency key unless `key` is given. Tokens are plain attributes so a test can follow a
    rotation."""

    def __init__(self, api: Api, body: dict):
        self.api, self.body = api, body
        self.feed, self.scanner, self.ops = (body[f"{r}_token"] for r in
                                             ("feed", "scanner", "ops"))
        self.team_token = {t["team_id"]: t["token"] for t in body["teams"]}
        self.t1 = self.team_token.get("t1")
        self.t2 = self.team_token.get("t2")

    # --- raw
    def post(self, token, path, body, key=DEFAULT, **kw):
        return self.api.post(path, body, token=token, key=key, **kw)

    def get(self, token, path, **params):
        return self.api.get(path, token=token, params=params or None)

    # --- one call per kind of request
    def release(self, package="libz", version="1.0.0", day=0, ecosystem=None, requires=None,
                **kw):
        body = {"package": package, "version": version, "day": day}
        if ecosystem is not None:
            body["ecosystem"] = ecosystem
        if requires is not None:
            body["requires"] = requires
        return self.post(self.feed, "/releases", body, **kw)

    def advisory(self, advisory_id="A1", package="libz", day=0, ranges=None, severity=50,
                 likelihood=100, ecosystem=None, **kw):
        ranges = ranges if ranges is not None else [{"introduced": "1.0.0", "fixed": "1.1.0"}]
        body = {"advisory_id": advisory_id, "package": package, "ranges": ranges,
                "severity": severity, "likelihood": likelihood, "day": day}
        if ecosystem is not None:
            body["ecosystem"] = ecosystem
        return self.post(self.feed, "/advisories", body, **kw)

    def exploit(self, advisory_id="A1", day=0, **kw):
        return self.post(self.feed, f"/advisories/{advisory_id}/exploited", {"day": day}, **kw)

    @staticmethod
    def rows(packages):
        """`{package: version}` (plain), `{"eco/package": version}`, or a list of rows."""
        if packages is None:
            return []
        if isinstance(packages, dict):
            out = []
            for key, version in sorted(packages.items()):
                row = {"package": key.split("/")[-1], "version": version}
                if "/" in key:
                    row["ecosystem"] = key.split("/")[0]
                out.append(row)
            return out
        return packages

    def scan(self, deployment_id="d1", day=0, packages=None, **kw):
        return self.post(self.scanner, f"/deployments/{deployment_id}/scans",
                         {"day": day, "packages": self.rows(packages)}, **kw)

    def change(self, deployment_id="d1", day=0, **fields):
        key = fields.pop("key", DEFAULT)
        return self.post(self.ops, f"/deployments/{deployment_id}/changes",
                         {"day": day, **fields}, key=key)

    def plan(self, day=0, slots=1, **kw):
        return self.post(self.ops, "/plans", {"day": day, "slots": slots}, **kw)

    def token(self, token, day=0, role=None, team_id=None, **kw):
        body = {"token": token, "day": day}
        if role is not None:
            body["role"] = role
        if team_id is not None:
            body["team_id"] = team_id
        return self.post(self.ops, "/tokens", body, **kw)

    def yank(self, package="libz", version="1.0.0", day=0, ecosystem=None, **kw):
        body = {"package": package, "version": version, "day": day}
        if ecosystem is not None:
            body["ecosystem"] = ecosystem
        return self.post(self.feed, "/yanks", body, **kw)

    def freeze(self, deployment_id="d1", start=0, until=0, day=0, token=None, **kw):
        return self.post(token or self.ops, "/freezes",
                         {"deployment_id": deployment_id, "from": start, "until": until,
                          "day": day}, **kw)

    # --- reads
    def exposures(self, token=None, **params):
        return self.get(token or self.ops, "/exposures", **params)

    def all_exposures(self, token=None, limit=500, **params):
        """Every row, following `has_more` with `after`."""
        rows, after = [], None
        while True:
            q = dict(params, limit=limit)
            if after:
                q["after"] = after
            body = ok(self.exposures(token, **q)).json()
            rows += body["exposures"]
            if not body["has_more"]:
                return rows
            last = body["exposures"][-1]
            after = f"{last['deployment_id']}/{last['advisory_id']}"

    def summary(self):
        return ok(self.get(self.ops, "/summary")).json()

    def deployment(self, deployment_id="d1", token=None):
        return ok(self.get(token or self.ops, f"/deployments/{deployment_id}")).json()["deployment"]

    def advisory_record(self, advisory_id="A1"):
        return ok(self.get(self.ops, f"/advisories/{advisory_id}")).json()["advisory"]

    # --- set-ups
    def libz(self, versions=("1.0.0", "1.1.0", "1.2.0"), day=0, ecosystem=None):
        for v in versions:
            ok(self.release("libz", v, day, ecosystem), 201)
        return self

    def exposed(self, deployment_id="d1", day=0, severity=50, advisory_id="A1",
                running="1.0.0", ecosystem=None, **kw):
        """libz releases, an advisory for [1.0.0, 1.1.0) and `deployment_id` scanned running
        `running`."""
        self.libz(day=day, ecosystem=ecosystem)
        ok(self.advisory(advisory_id, day=day, severity=severity, ecosystem=ecosystem, **kw), 201)
        key = f"{ecosystem}/libz" if ecosystem else "libz"
        ok(self.scan(deployment_id, day, {key: running}), 200)
        return self


def reset_body(body: dict, base_url: str):
    resp = httpx.post(f"{base_url}/_test/reset", json=body, timeout=LONG_LIMIT)
    return resp


@pytest.fixture
def make_fleet(base_url, anon):
    """Reset the service with a body and return a Fleet for it."""
    def _make(body: dict | None = None) -> Fleet:
        body = body or std_reset()
        resp = reset_body(body, base_url)
        assert resp.status_code == 204, f"reset -> {resp.status_code} {resp.text[:300]}"
        return Fleet(anon, body)
    return _make


@pytest.fixture
def fleet(make_fleet) -> Fleet:
    return make_fleet()


@pytest.fixture
def restart(base_url):
    """Kill the service without warning and wait until it is healthy again."""
    def _restart():
        command = os.environ.get("EXPOSURE_RESTART_CMD")
        if not command:
            pytest.fail("this check restarts the service: set EXPOSURE_RESTART_CMD "
                        "(run_tests.sh does)")
        done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=120,
                              check=False)
        assert done.returncode == 0, f"restart failed: {done.stderr[:300]}"
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"{base_url}/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, "no 200 from /health 60 s after a restart"
            time.sleep(0.2)
    return _restart


@pytest.fixture(scope="session")
def previous_url(request) -> str:
    url = request.config.getoption("--previous-url")
    if not url:
        pytest.fail("--previous-url (or EXPOSURE_PREVIOUS_URL) is required: the accepted stage-1 "
                    "service; run_tests.sh starts it")
    return url.rstrip("/")


@pytest.fixture
def make_previous(previous_url):
    """Reset the accepted stage 1 service with a body and return a Fleet for it."""
    made = []

    def _make(body: dict | None = None) -> Fleet:
        body = body or std_reset()
        resp = reset_body(body, previous_url)
        assert resp.status_code == 204, f"previous reset -> {resp.status_code} {resp.text[:300]}"
        made.append(Api(previous_url))
        return Fleet(made[-1], body)

    yield _make
    for one in made:
        one.close()


@pytest.fixture(scope="session")
def previous2_url(request) -> str:
    url = request.config.getoption("--previous2-url")
    if not url:
        pytest.fail("--previous2-url (or EXPOSURE_PREVIOUS2_URL) is required: the accepted stage-2 "
                    "service; run_tests.sh starts it")
    return url.rstrip("/")


@pytest.fixture
def make_previous2(previous2_url):
    """Reset the accepted stage 2 service with a body and return a Fleet for it."""
    made = []

    def _make(body: dict | None = None) -> Fleet:
        body = body or std_reset()
        resp = reset_body(body, previous2_url)
        assert resp.status_code == 204, f"previous2 reset -> {resp.status_code} {resp.text[:300]}"
        made.append(Api(previous2_url))
        return Fleet(made[-1], body)

    yield _make
    for one in made:
        one.close()


@pytest.fixture(scope="session")
def browser(base_url):
    from playwright import sync_api
    with sync_api.sync_playwright() as driver:
        try:
            instance = driver.chromium.launch(channel="chromium")
        except Exception:                       # no full chromium: the default build
            instance = driver.chromium.launch()
        yield instance
        instance.close()


__all__ = ["Fleet", "std_reset", "new_key"]
