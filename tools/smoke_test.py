#!/usr/bin/env python3
"""Check a running Highway Saathi server end to end, from outside, like the app would.

    python tools/smoke_test.py https://highway-saathi.onrender.com
    python tools/smoke_test.py http://localhost:8000

Set FLEET_KEY in the environment to also check what needs a sign-in; without it those checks
only make sure the server refuses strangers.

Checks the health endpoint (and which roads are loaded), the three pages, the state API,
a text-mode chat turn, the alert push stream, the voice switch, and that the Android app's
origin (https://localhost) is allowed by CORS. Changes nothing on the server. A sleeping
free instance can take a minute to answer the first request; this waits for it.
Standard library only. Exit code 0 when every check passes.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

UA = {"User-Agent": "highway-saathi-smoke-test"}


def req(base: str, path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None, timeout: float = 30, auth: bool = True):
    data = json.dumps(body).encode() if body is not None else None
    key = {"X-Fleet-Key": os.environ["FLEET_KEY"]} if os.environ.get("FLEET_KEY") and auth else {}
    h = {**UA, **key, **({"Content-Type": "application/json"} if data else {}), **(headers or {})}
    r = urllib.request.Request(base + path, data=data, method=method, headers=h)
    return urllib.request.urlopen(r, timeout=timeout)


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    base = sys.argv[1].rstrip("/")
    results: list[tuple[str, bool, str]] = []

    def check(name: str, fn) -> None:
        t = time.monotonic()
        try:
            info = fn() or ""
            results.append((name, True, f"{info} ({(time.monotonic() - t) * 1000:.0f} ms)"))
        except Exception as exc:  # noqa: BLE001
            results.append((name, False, str(exc)))

    # Wake the server up first (free hosts sleep).
    deadline = time.monotonic() + 180
    while True:
        try:
            with req(base, "/healthz", timeout=60) as r:
                health = json.load(r)
            break
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() > deadline:
                print(f"FAIL  server did not answer /healthz within 3 minutes: {exc}")
                return 1
            print(f"  waiting for the server to wake up ({exc})")
            time.sleep(10)

    def roads():
        meta = health.get("roads_meta") or {}
        if health.get("roads") == "demo":
            raise RuntimeError("server is on the DEMO roads; run the 'Build road data' workflow and redeploy")
        return f"{health.get('roads')} roads, regions {meta.get('regions')}, fetched {meta.get('fetched')}, version {health.get('version')}"

    check("health and real roads", roads)

    for page in ("/", "/driver?truck=T2", "/fleet"):
        def get_page(p=page):
            with req(base, p) as r:
                html = r.read().decode("utf-8", "replace")
            if "<html" not in html.lower():
                raise RuntimeError("not an HTML page")
            return f"{len(html)} bytes"
        check(f"page {page}", get_page)

    def locked():
        for path in ("/api/state", "/api/fleet", "/api/chalans", "/api/identity/fleet", "/api/auth/devices"):
            try:
                with req(base, path, auth=False) as r:
                    raise RuntimeError(f"{path} answered {r.status} to a stranger")
            except urllib.error.HTTPError as e:
                if e.code not in (401, 503):
                    raise RuntimeError(f"{path} answered {e.code}") from e
        return "strangers are refused"

    try:  # with no key set on the server, its own computer counts as the owner
        with req(base, "/api/auth/me", auth=False) as r:
            local = json.load(r).get("role") == "owner"
    except (urllib.error.URLError, ValueError):
        local = False
    if not local:
        check("sign-in", locked)
        if not os.environ.get("FLEET_KEY"):
            print("FLEET_KEY is not set here, so the checks that need a sign-in are skipped")

    def state():
        with req(base, "/api/state?truck=T2") as r:
            s = json.load(r)
        return f"{len(s.get('trucks', []))} trucks, dataset {s.get('dataset')}"

    signed = local or bool(os.environ.get("FLEET_KEY"))
    if signed:
        check("state API", state)

    def chat():
        with req(base, "/api/chat", "POST", {"session": "smoke-" + uuid.uuid4().hex[:8], "role": "driver", "truck_id": "T2", "greet": True}) as r:
            c = json.load(r)
        if not c.get("text"):
            raise RuntimeError("empty reply")
        return repr(c["text"][:60])

    if signed:
        check("text-mode chat", chat)

    def stream():
        with req(base, "/api/stream?truck=T2", headers={"Accept": "text/event-stream"}, timeout=20) as r:
            ctype = r.headers.get("Content-Type", "")
            first = r.readline().decode()
        if "text/event-stream" not in ctype or not first.startswith("retry:"):
            raise RuntimeError(f"unexpected stream start {first!r} ({ctype})")
        return "stream opens and is not buffered"

    if signed:
        check("alert push stream", stream)

    def voice():
        with req(base, "/api/voice/status") as r:
            v = json.load(r)
        return "voice keys set" if v.get("enabled") else "voice NOT configured (text mode only)"

    if signed:
        check("voice switch", voice)

    def cors():
        with req(base, "/api/state", "OPTIONS", headers={"Origin": "https://localhost", "Access-Control-Request-Method": "GET"}) as r:
            allowed = r.headers.get("Access-Control-Allow-Origin")
        if allowed != "https://localhost":
            raise RuntimeError(f"Android app origin not allowed (got {allowed!r})")
        return "Android app origin allowed"

    check("CORS for the Android app", cors)

    width = max(len(n) for n, _, _ in results)
    for name, ok, info in results:
        print(f"{'ok  ' if ok else 'FAIL'}  {name:{width}}  {info}")
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
