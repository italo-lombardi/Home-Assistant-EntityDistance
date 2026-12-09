#!/usr/bin/env python3
"""Smoke test for Entity Distance v0.4.8 — shutdown-crash fix.

Reproduces/guards the crash fixed in 0.4.8:
  RuntimeError: Executor shutdown has been called
A full HA stop never unloads config entries, so the coordinator's state-change
debouncer was never cancelled; a pending debounced async_recalculate could fire
during teardown and reach Store.async_save -> run_in_executor after the event
loop's default executor had been torn down. The fix shuts the debouncer down on
EVENT_HOMEASSISTANT_STOP and early-returns from recalculate/save during teardown.

A shutdown-timing crash cannot be fully self-driven over the HTTP API — it needs
a real HA process restart (homeassistant.restart, which exits with the restart
code; NOT a config-entry reload). This script is therefore two-phase:

  Phase ARM (default): inject a coordinate change to ARM the debouncer, then
  either (a) if SMOKE_RESTART=1 is set, POST /api/services/homeassistant/restart
  to trigger the stop-with-pending-debounce window, or (b) print a manual
  "restart HA now" instruction and SKIP. Returns immediately — NO sleep, so the
  debounce timer is still pending when the stop begins.

  Phase CHECK (SMOKE_PHASE=check, run AFTER HA is back up): assert 'Executor
  shutdown has been called' is ABSENT from the logs. The crash happens while the
  OLD process shuts down, and on restart HA rotates that boot's log to
  home-assistant.log.1, so GET /api/error_log (new boot only) cannot see it.
  Pass the rotated file(s) in SMOKE_LOG_FILES (comma-separated paths, e.g.
  config/home-assistant.log.1). Without it the check only covers the new boot's
  log and is reported as SKIP (inconclusive), never PASS. SMOKE_SINCE (epoch
  seconds) is informational only: it is printed, not used to filter lines.

Usage:
    # 1. Arm + restart (opt-in auto restart):
    SMOKE_RESTART=1 python3 tests/smoke_v052.py
    # ...prints SMOKE_SINCE=<epoch>. Wait for HA to come back, then:
    SMOKE_PHASE=check SMOKE_SINCE=<epoch> SMOKE_LOG_FILES=<config>/home-assistant.log.1 \\
        python3 tests/smoke_v052.py

    # Or arm, restart HA yourself, then check:
    python3 tests/smoke_v052.py            # arms, prints manual instruction + SMOKE_SINCE
    SMOKE_PHASE=check SMOKE_SINCE=<epoch> python3 tests/smoke_v052.py

Requirements:
    - HA running at http://localhost:8123
    - Long-lived token in HA_TOKEN env var: export HA_TOKEN=<your-token>
    - entity_distance configured with device_tracker.test_alice + test_bob
"""

import json
import os
import random as _random
import sys
import time
import urllib.error
import urllib.request

HA = "http://localhost:8123"
TOKEN = os.environ.get("HA_TOKEN")
if not TOKEN:
    print("ERROR: set HA_TOKEN environment variable before running smoke tests")
    print("  export HA_TOKEN=<your-long-lived-token>")
    sys.exit(1)

HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
SKIP = "\033[33mSKIP\033[0m"

CRASH_MARKER = "Executor shutdown has been called"
_LON = -6.2603
_ALICE_LAT = 53.3498
_BOB_LAT = 53.3499
_nudge = _random.randint(10000, 99999)


def api(path, method="GET", data=None, raw=False):
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(f"{HA}/api{path}", headers=HEADERS, method=method, data=body)
    with urllib.request.urlopen(req, timeout=10) as r:
        payload = r.read()
        return payload.decode() if raw else json.loads(payload)


def inject(entity_id, lat, lon, accuracy=10):
    global _nudge
    _nudge += 1
    attrs = {
        "latitude": lat + _nudge * 0.000001,
        "longitude": lon,
        "gps_accuracy": accuracy,
        "source_type": "gps",
    }
    api(f"/states/{entity_id}", method="POST", data={"state": "not_home", "attributes": attrs})


def section(title):
    print(f"\n{'─' * 60}\n  {title}\n{'─' * 60}")


def phase_arm() -> int:
    section("ARM: inject a state change to leave a debounce timer pending")
    since = int(time.time())
    # Inject ONCE and return immediately — do NOT sleep. The coordinator's
    # debouncer now has a pending timer; a stop started now hits the bug window.
    inject("device_tracker.test_alice", _ALICE_LAT, _LON)
    inject("device_tracker.test_bob", _BOB_LAT, _LON)
    print(f"  armed debounce at epoch {since}")

    if os.environ.get("SMOKE_RESTART") == "1":
        try:
            api("/services/homeassistant/restart", method="POST", data={})
            print(f"  {PASS}  restart requested (homeassistant.restart)")
        except urllib.error.HTTPError as e:
            # e.g. invalid-config rejection — can't restart; treat as SKIP.
            print(f"  {SKIP}  restart rejected ({e.code}); restart HA manually")
        except urllib.error.URLError:
            # Connection dropped = HA is going down, which is the expected case.
            print(f"  {PASS}  connection closed — HA is stopping")
    else:
        print(f"  {SKIP}  SMOKE_RESTART not set — restart HA now, manually")

    print("\n  NEXT: once HA is back up, run:")
    print(f"    SMOKE_PHASE=check SMOKE_SINCE={since} python3 tests/smoke_v052.py")
    print(f"\nSMOKE_SINCE={since}")
    return since


def phase_check() -> bool | None:
    """True = PASS, False = FAIL, None = inconclusive (old boot's log not supplied)."""
    section("CHECK: logs must not contain the executor-shutdown crash")
    since = int(os.environ.get("SMOKE_SINCE", "0"))
    files = [p for p in os.environ.get("SMOKE_LOG_FILES", "").split(",") if p]
    logs = {}
    try:
        logs["/api/error_log"] = api("/error_log", raw=True)
    except Exception as e:  # noqa: BLE001
        print(f"  {FAIL}  could not fetch /api/error_log: {e}")
        return False
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                logs[path] = fh.read()
        except OSError as e:
            print(f"  {FAIL}  could not read {path}: {e}")
            return False

    hits = [
        f"{src}: {ln}"
        for src, text in logs.items()
        for ln in text.splitlines()
        if CRASH_MARKER in ln
    ]
    if hits:
        print(f"  {FAIL}  '{CRASH_MARKER}' found")
        for ln in hits[:6]:
            print(f"    {ln}")
        return False
    if not files:
        print(
            f"  {SKIP}  no SMOKE_LOG_FILES: the old boot's rotated log was not checked, "
            "so absence in /api/error_log proves nothing"
        )
        return None
    print(
        f"  {PASS}  '{CRASH_MARKER}' absent from {', '.join(logs)}"
        + (f"  [armed at {since}]" if since else "")
    )
    return True


def main() -> int:
    phase = os.environ.get("SMOKE_PHASE", "arm")
    if phase == "check":
        return 1 if phase_check() is False else 0
    phase_arm()
    # Arming phase has no pass/fail of its own — it sets up the CHECK run.
    return 0


if __name__ == "__main__":
    sys.exit(main())
