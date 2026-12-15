#!/usr/bin/env python3
"""Smoke tests for Entity Distance — indoor GPS flicker does not commit a direction.

Originally v0.4.6 (N=2 hysteresis). Since 0.5.2 there is no N=2: Direction is the sign
of the least-squares slope of each side's last ~2 min of fixes, Stationary while that
slope is inside the GPS noise line (per side max(15 m, 2 x mean accuracy) over the span,
1 km/h floor). So:
    - a bounce smaller than 2 x accuracy (here ~60 m at acc=40, line 80 m) never commits
      a direction, out or back, and the Approaching binary sensor stays off;
    - a real move commits on ONE fix (no second confirming fix needed).
settle() parks both for > 120 s so the window holds only parked fixes (whatever the
previous test or smoke left in it has aged out).

Usage:
    python3 tests/smoke_v047.py

Requirements:
    - HA running at http://localhost:8123
    - Long-lived token in HA_TOKEN env var: export HA_TOKEN=<your-token>
    - entity_distance integration configured with device_tracker.test_alice + device_tracker.test_bob
    - Integration slug: test_alice_test_bob
"""

import json
import os
import sys
import time
import urllib.request

HA = "http://localhost:8123"
TOKEN = os.environ.get("HA_TOKEN")
if not TOKEN:
    print("ERROR: set HA_TOKEN environment variable before running smoke tests")
    print("  export HA_TOKEN=<your-long-lived-token>")
    sys.exit(1)
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
SLUG = "test_alice_test_bob"

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"

results: list[tuple[str, bool, str]] = []


def api(path, method="GET", data=None):
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(f"{HA}/api{path}", headers=HEADERS, method=method, data=body)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


_nudge = 0


def inject(entity_id, lat, lon, accuracy=40):
    global _nudge
    _nudge += 1
    attrs = {
        "latitude": lat + _nudge * 1e-10,  # < 1 mm: a unique state (and fix) per call
        "longitude": lon,
        "gps_accuracy": accuracy,
        "source_type": "gps",
    }
    api(f"/states/{entity_id}", method="POST", data={"state": "not_home", "attributes": attrs})


def state(entity_id):
    try:
        return api(f"/states/{entity_id}")
    except Exception:
        return None


def check(name, condition, detail=""):
    ok = bool(condition)
    results.append((name, ok, detail))
    mark = PASS if ok else FAIL
    print(f"  {mark}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def section(title):
    print(f"\n{'─' * 60}")
    print(f"  {title}")
    print(f"{'─' * 60}")


# ---------------------------------------------------------------------------
# Test groups
# ---------------------------------------------------------------------------


def test_sensors_available():
    section("Sensors available")
    s = state(f"sensor.{SLUG}_direction")
    check("Direction sensor exists", s is not None, str(s))
    if s:
        check("Not unavailable", s["state"] != "unavailable", s["state"])

    s2 = state(f"binary_sensor.{SLUG}_in_proximity")
    check("Approaching binary sensor exists", s2 is not None)


_HOME = (53.3498, -6.2603)
_BOUNCE_DLAT = 0.00054  # ~60 m: under the 80 m noise line at acc=40


def settle(accuracy=40):
    """Park both at _HOME for > 120 s: the slope window then holds only parked fixes."""
    for wait in (125, 7):
        inject("device_tracker.test_alice", *_HOME, accuracy=accuracy)
        inject("device_tracker.test_bob", *_HOME, accuracy=accuracy)
        time.sleep(wait)


def _dir():
    s = state(f"sensor.{SLUG}_direction")
    return s["state"] if s else "missing"


def test_single_oscillating_tick_suppressed():
    """Indoor GPS drift: a bounce inside the noise line must NOT commit a direction.

    Both parked at home, acc=40 (noise line 2 x 40 = 80 m). Bob's GPS bounces ~60 m out
    and straight back: Direction stays Stationary throughout.
    """
    section("Single indoor GPS oscillation does NOT commit a direction")

    settle()
    d = _dir()
    check("Baseline direction is stationary (both parked > 120 s)", d == "stationary", d)

    inject("device_tracker.test_bob", _HOME[0] - _BOUNCE_DLAT, _HOME[1], accuracy=40)  # out
    time.sleep(7)
    d = _dir()
    check("Bounce out (~60 m < 80 m noise line) stays stationary", d == "stationary", d)

    inject("device_tracker.test_bob", *_HOME, accuracy=40)  # and straight back
    time.sleep(7)
    d = _dir()
    check("Bounce back also stays stationary", d == "stationary", d)

    s = state(f"binary_sensor.{SLUG}_approaching")
    check(
        "Approaching binary sensor stayed off through the bounce",
        s is not None and s["state"] == "off",
        s["state"] if s else "missing",
    )


def test_one_fix_commits_departure():
    """Real departure: ONE fix beyond the noise line commits diverging (no N=2 wait)."""
    section("One GPS fix commits direction (real departure)")

    settle(accuracy=15)
    inject("device_tracker.test_bob", 53.3558, -6.2603, accuracy=15)  # ~666 m away
    time.sleep(7)
    d = _dir()
    check("First departure fix commits diverging", d == "diverging", d)

    inject("device_tracker.test_bob", 53.3618, -6.2603, accuracy=15)  # another ~666 m
    time.sleep(7)
    d = _dir()
    check("Second departure fix still diverging", d == "diverging", d)


def test_oscillation_then_real_departure():
    """Oscillation then departure: flicker suppressed, real movement detected at once."""
    section("Oscillation then real departure — flicker suppressed, departure detected")

    settle()  # Bob drives back from ~1.3 km and parks
    inject("device_tracker.test_bob", _HOME[0] - _BOUNCE_DLAT, _HOME[1], accuracy=40)
    time.sleep(7)
    d = _dir()
    check("Oscillation tick suppressed (still stationary)", d == "stationary", d)

    inject("device_tracker.test_bob", 53.3558, -6.2603, accuracy=15)
    time.sleep(7)
    d = _dir()
    check("Real departure detected on its first fix (diverging)", d == "diverging", d)


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def summary():
    section("Summary")
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    failed = [(name, detail) for name, ok, detail in results if not ok]
    print(f"\n  {passed}/{total} passed")
    if failed:
        print("\n  FAILURES:")
        for name, detail in failed:
            print(f"    {FAIL}  {name}  [{detail}]")
    print()
    return len(failed) == 0


if __name__ == "__main__":
    print("\nEntity Distance Smoke Tests — indoor GPS flicker vs real departure")
    print(f"HA: {HA}  slug: {SLUG}\n")

    test_sensors_available()
    test_single_oscillating_tick_suppressed()
    test_one_fix_commits_departure()
    test_oscillation_then_real_departure()

    ok = summary()
    sys.exit(0 if ok else 1)
