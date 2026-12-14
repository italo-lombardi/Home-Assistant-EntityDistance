#!/usr/bin/env python3
"""Smoke tests for Entity Distance v0.4.6 — N=2 direction hysteresis.

Fix verified: a single indoor GPS oscillation tick must NOT flip a stationary pair to
approaching/diverging. Only two consecutive GPS fixes agreeing on the new direction
commit it. This prevents the 'approaching' binary sensor from flapping ON/OFF when both
entities are stationary indoors with noisy GPS.

0.5.2 rules these tests are written against:
    - threshold = max(15 m, 0.5 x noise budget), budget = sum of the 4 accuracies
      (acc=40 on both -> 160 m -> threshold 80 m; confident move >= 4 x = 320 m);
    - a sub-threshold fix commits Stationary only once its baseline is >= 54 s old
      (younger: held, baseline kept) -> settle() waits > 60 s before asserting it;
    - N=2 applies to a CHANGE of direction; a move >= 4 x threshold commits at once.
    So the oscillation is sized between the threshold and the confident cutoff, and
    starts from a genuinely committed Stationary.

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
SKIP = "\033[33mSKIP\033[0m"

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
# acc=40 → threshold 80 m, confident 320 m: a ~120 m indoor bounce crosses the threshold
# (it would flip direction without hysteresis) yet is not a confident move.
_OSC_DLAT = 0.00108  # ~120 m


def settle(accuracy=40):
    """Park both at _HOME until Stationary is genuinely committed (not a held direction).

    Fix 1 absorbs whatever the previous test left (a move, or a teleport that clears the
    baseline); fix 2 seeds the baseline if it was cleared; fix 3 comes > 54 s later with
    ~0 delta, so Stationary commits. Both sides report each time (no still-partner hold).
    """
    for wait in (7, 7 + 60, 7):
        inject("device_tracker.test_alice", *_HOME, accuracy=accuracy)
        inject("device_tracker.test_bob", *_HOME, accuracy=accuracy)
        time.sleep(wait)


def test_single_oscillating_tick_suppressed():
    """Indoor GPS drift: a single bounce must NOT commit a direction on a stationary pair.

    Both parked at home, acc=40 (threshold 80 m). Bob's GPS bounces ~120 m out and
    straight back: each tick crosses the threshold in a new direction, so each is a
    single unconfirmed change and Direction stays Stationary throughout.
    """
    section("Single indoor GPS oscillation does NOT commit a direction")

    settle()
    s_baseline = state(f"sensor.{SLUG}_direction")
    check(
        "Baseline direction is stationary (both parked at the same location > 54 s)",
        s_baseline is not None and s_baseline["state"] == "stationary",
        s_baseline["state"] if s_baseline else "missing",
    )

    inject("device_tracker.test_bob", _HOME[0] - _OSC_DLAT, _HOME[1], accuracy=40)  # out
    time.sleep(7)
    s_after = state(f"sensor.{SLUG}_direction")
    check(
        "Single oscillating tick (~120 m out) stays stationary (N=2 hysteresis suppressed)",
        s_after is not None and s_after["state"] == "stationary",
        s_after["state"] if s_after else "missing",
    )

    inject("device_tracker.test_bob", *_HOME, accuracy=40)  # and straight back
    time.sleep(7)
    s_back = state(f"sensor.{SLUG}_direction")
    check(
        "Bounce back (~120 m, opposite direction) also stays stationary",
        s_back is not None and s_back["state"] == "stationary",
        s_back["state"] if s_back else "missing",
    )

    s_approaching = state(f"binary_sensor.{SLUG}_approaching")
    check(
        "Approaching binary sensor stayed off through the bounce",
        s_approaching is not None and s_approaching["state"] == "off",
        s_approaching["state"] if s_approaching else "missing",
    )


def test_two_consecutive_approaching_commits():
    """Real departure: two GPS fixes both showing distance increase → diverging commits.

    Tests that the hysteresis does NOT suppress legitimate departures. At acc=15 a
    ~666 m step is a confident move (>= 4 x the 30 m threshold), so the first tick may
    already commit diverging; the second must.
    """
    section("Two consecutive GPS fixes commit direction (real departure)")

    # Baseline: both at same spot
    inject("device_tracker.test_alice", 53.3498, -6.2603, accuracy=15)
    inject("device_tracker.test_bob", 53.3498, -6.2603, accuracy=15)
    time.sleep(7)

    # First diverging tick — confident at acc=15: may already commit
    inject("device_tracker.test_bob", 53.3558, -6.2603, accuracy=15)  # ~666m away
    time.sleep(7)

    s_first = state(f"sensor.{SLUG}_direction")
    check(
        "After first diverging tick: stationary or diverging (confident move may commit at once)",
        s_first is not None and s_first["state"] in ("stationary", "diverging"),
        s_first["state"] if s_first else "missing",
    )

    # Second confirming diverging tick — commits direction
    inject("device_tracker.test_bob", 53.3618, -6.2603, accuracy=15)  # another ~666m
    time.sleep(7)

    s_second = state(f"sensor.{SLUG}_direction")
    check(
        "After second confirming diverging tick: direction committed to diverging",
        s_second is not None and s_second["state"] == "diverging",
        s_second["state"] if s_second else "missing",
    )


def test_oscillation_then_real_departure():
    """Oscillation then departure: flicker suppressed, real movement detected."""
    section("Oscillation then real departure — flicker suppressed, departure detected")

    settle()  # Bob drives back from ~1.3 km and parks; Stationary commits after > 54 s

    # Oscillate once (~120 m, above threshold, below confident) — must be suppressed
    inject("device_tracker.test_bob", _HOME[0] - _OSC_DLAT, _HOME[1], accuracy=40)
    time.sleep(7)

    s_flicker = state(f"sensor.{SLUG}_direction")
    check(
        "Oscillation tick suppressed (still stationary)",
        s_flicker is not None and s_flicker["state"] == "stationary",
        s_flicker["state"] if s_flicker else "missing",
    )

    # Real departure — two confirming ticks diverging
    inject("device_tracker.test_bob", 53.3558, -6.2603, accuracy=15)
    time.sleep(7)
    inject("device_tracker.test_bob", 53.3618, -6.2603, accuracy=15)
    time.sleep(7)

    s_departure = state(f"sensor.{SLUG}_direction")
    check(
        "Real departure detected (diverging committed after 2 confirming ticks)",
        s_departure is not None and s_departure["state"] == "diverging",
        s_departure["state"] if s_departure else "missing",
    )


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
    print("\nEntity Distance v0.4.6 Smoke Tests — N=2 direction hysteresis")
    print(f"HA: {HA}  slug: {SLUG}\n")

    test_sensors_available()
    test_single_oscillating_tick_suppressed()
    test_two_consecutive_approaching_commits()
    test_oscillation_then_real_departure()

    ok = summary()
    sys.exit(0 if ok else 1)
