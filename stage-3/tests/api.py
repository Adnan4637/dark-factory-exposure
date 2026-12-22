"""A small HTTP client for the acceptance tests.

Every call is held to the spec's 1 s limit (10 s for POST /_test/reset and /_test/import).
Nothing here imports product code or the shipped tests.
"""
from __future__ import annotations

import json
import time
import uuid

import httpx

LIMIT = 1.0
LONG_LIMIT = 10.0
DEFAULT = object()


def new_key() -> str:
    """A fresh idempotency key."""
    return uuid.uuid4().hex


class Api:
    """One connection pool; not shared between threads."""

    def __init__(self, base_url: str, limit: float = LIMIT, legacy: int = 0):
        """`legacy` 1 or 2 drops what later stages added to every record from every JSON answer
        (see `scrub`), so that the stage 1 and 2 checks, which compare whole records, read a
        stage 3 service as they read the earlier ones."""
        self.base_url = base_url.rstrip("/")
        self.limit = limit
        self.legacy = legacy
        self.http = httpx.Client(base_url=self.base_url, timeout=limit)
        self.slowest = 0.0

    def close(self) -> None:
        self.http.close()

    def call(self, method: str, path: str, body=DEFAULT, *, token=None, key=DEFAULT,
             params=None, raw: bytes | None = None, headers: dict | None = None,
             timeout: float | None = None) -> httpx.Response:
        """Send a request. `token` None sends no Authorization header. `key` DEFAULT sends a
        fresh Idempotency-Key on POST, None sends none. `raw` sends exact bytes as the body."""
        hdrs = dict(headers or {})
        if token is not None:
            hdrs.setdefault("Authorization", f"Bearer {token}")
        if method == "POST":
            if key is DEFAULT:
                key = new_key()
            if key is not None:
                hdrs.setdefault("Idempotency-Key", key)
        kwargs: dict = {"headers": hdrs}
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")
            kwargs["content"] = raw
        elif body is not DEFAULT:
            kwargs["json"] = body
        if params:
            kwargs["params"] = params
        if timeout is not None:
            kwargs["timeout"] = timeout
        started = time.monotonic()
        resp = self.http.request(method, path, **kwargs)
        self.slowest = max(self.slowest, time.monotonic() - started)
        if self.legacy and not path.startswith("/_test/") and resp.content[:1] in (b"{", b"["):
            before = resp.json()
            after = scrub(before, self.legacy)
            if after != before:                 # untouched answers keep their exact bytes
                resp._content = json.dumps(after).encode()
        return resp

    def get(self, path: str, token=None, **kw) -> httpx.Response:
        return self.call("GET", path, token=token, **kw)

    def post(self, path: str, body=DEFAULT, token=None, **kw) -> httpx.Response:
        return self.call("POST", path, body, token=token, **kw)


def scrub(value, level: int = 1):
    """`value` without what later stages added to every record, at every depth. Level 1: the
    `"ecosystem": "plain"` of stage 2, `"requires": []` and `"via"` of stage 3. Level 2: only the
    last two. A stage 1 or stage 2 check that compares whole records reads a stage 3 service
    through this."""
    if isinstance(value, dict):
        return {k: scrub(v, level) for k, v in value.items()
                if not (k == "ecosystem" and v == "plain" and level == 1)
                and not (k == "requires" and v == []) and k != "via"}
    if isinstance(value, list):
        return [scrub(v, level) for v in value]
    return value


def without_plain(value):
    return scrub(value, 1)


def describe(resp: httpx.Response) -> str:
    text = resp.text
    if len(text) > 400:
        text = text[:400] + "..."
    return f"{resp.request.method} {resp.request.url.path} -> {resp.status_code} {text!r}"


def ok(resp: httpx.Response, status: int = 200) -> httpx.Response:
    """Assert the status, showing the request and body on failure."""
    assert resp.status_code == status, f"expected {status}. {describe(resp)}"
    return resp


def error(resp: httpx.Response, status: int, code: str) -> httpx.Response:
    """Assert the status and the error code, and the shape of the error envelope."""
    assert resp.status_code == status, f"expected {status} {code}. {describe(resp)}"
    try:
        body = resp.json()
    except ValueError:
        raise AssertionError(f"error body is not JSON. {describe(resp)}") from None
    assert isinstance(body, dict) and set(body) == {"error"} and isinstance(body["error"], dict), \
        f"error body must be {{'error': {{...}}}}. {describe(resp)}"
    assert body["error"].get("code") == code, f"expected code {code}. {describe(resp)}"
    assert isinstance(body["error"].get("message"), str), f"error.message missing. {describe(resp)}"
    return resp


def subset(got, want):
    """The parts of `got` that `want` names, at every depth, for comparing with `want`."""
    if isinstance(want, dict) and isinstance(got, dict):
        return {k: subset(got.get(k, "(missing)"), v) for k, v in want.items()}
    if isinstance(want, list) and isinstance(got, list) and len(got) == len(want):
        return [subset(g, w) for g, w in zip(got, want)]
    return got
