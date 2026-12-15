#!/usr/bin/env python3
"""Smoke tests for Entity Distance — direction/approaching/speed on a real drive.

Originally v0.4.6 (F1-F5). Rewritten for the 0.5.2 rules: Direction / Approach Speed /
ETA come from the least-squares slope of each side's fixes of the last ~2 min (stamped at
arrival), Stationary inside the GPS noise line (per side max(15 m, 2 x mean accuracy) over
the span, 1 km/h floor), one fix commits, speed = |slope| with nothing subtracted.

    F1 — a fix-less 60 s timer tick changes nothing: 'approaching' holds, and the next real
         fix gives a plausible speed (no tick-shortened interval -> no 611 km/h).
    F2 — a real move commits on its FIRST fix; a move inside the noise line (< 2 x
         accuracy) stays stationary, also across a timer tick.
    F3 — a 1-tick GPS dropout (no coordinates) inside the display grace window does not
         reset Direction; the first fix after it keeps 'approaching' (the dropout is not
         a fix: the device's list survives it, so that fix has a rate).
    F4 — Approach Speed is never above the true rate on a noisy (acc=150) approach and
         not 0, and on a steady > 2 min drive it IS the true rate (+-10 %): no clamp, no
         noise subtraction.

LIVE-CONFIG (test_alice_test_bob pair): max_speed_kmh = 0 = no teleport check at all;
debounce_s = 5 -> sleep 7 s after each inject. Each test first parks both trackers for
> 120 s (park()) so fixes left by the previous test have aged out of the slope window.

Usage:
    python3 tests/smoke_v048.py

Requirements:
    - HA running at http://localhost:8123
    - Long-lived token in HA_TOKEN env var: export HA_TOKEN=<your-token>
    - entity_distance configured with device_tracker.test_alice + device_tracker.test_bob
    - Integration slug: test_alice_test_bob
"""

import contextlib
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

_HOME_LAT = 53.3498
_LON = -6.2603


def api(path, method="GET", data=None):
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(f"{HA}/api{path}", headers=HEADERS, method=method, data=body)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


_nudge = 0


def inject(entity_id, lat, lon, accuracy=20):
    global _nudge
    _nudge += 1
    attrs = {
        "latitude": lat + _nudge * 1e-10,  # < 1 mm: a unique state (and fix) per call
        "longitude": lon,
        "gps_accuracy": accuracy,
        "source_type": "gps",
    }
    api(f"/states/{entity_id}", method="POST", data={"state": "not_home", "attributes": attrs})


def blip(entity_id):
    """Inject a 1-tick GPS dropout: a bare state with NO coordinates.

    Mirrors a phone that reports presence but briefly loses its fix (or a transient
    not_home/unknown between fixes). Coord extraction fails for this tick →
    _invalidate("coord_extraction_failed") → the pair enters the display grace window,
    exactly like the mid-drive zone-name oscillation that F3 protects against. Distinct
    from inject(), which always attaches coords and resolves to a valid fix.
    """
    api(
        f"/states/{entity_id}",
        method="POST",
        data={"state": "not_home", "attributes": {"source_type": "gps"}},
    )


def state(entity_id):
    try:
        return api(f"/states/{entity_id}")
    except Exception:
        return None


# The entity's display unit may be overridden (the dev HA shows mph): compare in km/h.
_TO_KMH = {"km/h": 1.0, "mph": 1.609344, "m/s": 3.6}


def _speed(slug=SLUG):
    """Approach speed in km/h, whatever unit the entity displays."""
    sp = state(f"sensor.{slug}_approach_speed")
    if sp and sp["state"] not in ("unknown", "unavailable"):
        with contextlib.suppress(ValueError):
            return float(sp["state"]) * _TO_KMH[sp["attributes"]["unit_of_measurement"]]
    return None


def park(bob_lat, accuracy=20):
    """Alice at home, Bob at bob_lat, both for > 120 s: the window holds only these fixes."""
    for wait in (125, 7):
        inject("device_tracker.test_alice", _HOME_LAT, _LON, accuracy=accuracy)
        inject("device_tracker.test_bob", bob_lat, _LON, accuracy=accuracy)
        time.sleep(wait)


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


def test_sensors_available():
    section("Sensors available")
    s = state(f"sensor.{SLUG}_direction")
    check("Direction sensor exists", s is not None, str(s["state"]) if s else "missing")
    s2 = state(f"binary_sensor.{SLUG}_approaching")
    check("Approaching binary sensor exists", s2 is not None)


def test_f1_approaching_holds_across_fixless_timer_tick():
    section("F1: 'approaching' holds across a fix-less 60s timer tick; post-gap speed sane")

    park(_HOME_LAT + 0.03)
    inject("device_tracker.test_bob", _HOME_LAT + 0.02, _LON, accuracy=20)  # ~1.1 km closer
    time.sleep(7)
    s1 = state(f"sensor.{SLUG}_direction")
    check(
        "approaching committed on the first closing fix",
        s1 is not None and s1["state"] == "approaching",
        s1["state"] if s1 else "missing",
    )

    # No new GPS fix for >60s → the 60s timer tick fires. Direction must HOLD.
    time.sleep(65)
    s2 = state(f"sensor.{SLUG}_direction")
    check(
        "approaching held across the fix-less 60s timer tick (not reset to stationary)",
        s2 is not None and s2["state"] == "approaching",
        s2["state"] if s2 else "missing",
    )

    # The post-gap fix is timed by fix arrival stamps (~72 s since the last real fix), not by
    # the timer tick. Pre-F1 divided the same ~1112 m move by a few seconds -> 600+ km/h.
    inject("device_tracker.test_bob", _HOME_LAT + 0.01, _LON, accuracy=20)
    time.sleep(7)
    s3 = state(f"sensor.{SLUG}_direction")
    check(
        "approaching still reads after the gap when a new fix arrives",
        s3 is not None and s3["state"] == "approaching",
        s3["state"] if s3 else "missing",
    )
    spv = _speed()
    check(
        "approach_speed on the post-gap fix is plausible (F1: no tick-corrupted delta_s)",
        spv is not None and spv < 300.0,
        f"{spv:.0f} km/h" if spv is not None else "missing",
    )


def test_f2_first_fix_commits_noise_does_not():
    section("F2: a real move commits on its first fix; a move inside the noise line does not")

    # acc=20 -> noise line 2 x 20 = 40 m. ~30 m stays stationary; ~1.1 km commits at once.
    base_lat = 53.40
    park(base_lat)
    d0 = state(f"sensor.{SLUG}_direction")
    check(
        "Parked > 120 s: 'stationary'",
        d0 is not None and d0["state"] == "stationary",
        d0["state"] if d0 else "missing",
    )
    inject("device_tracker.test_bob", base_lat - 0.00027, _LON, accuracy=20)  # ~30 m closer
    time.sleep(7)
    dm1 = state(f"sensor.{SLUG}_direction")
    check(
        "~30 m move (inside the 40 m noise line) stays 'stationary'",
        dm1 is not None and dm1["state"] == "stationary",
        dm1["state"] if dm1 else "missing",
    )
    time.sleep(65)
    dm_tick = state(f"sensor.{SLUG}_direction")
    check(
        "Still 'stationary' after a fix-less timer tick",
        dm_tick is not None and dm_tick["state"] == "stationary",
        dm_tick["state"] if dm_tick else "missing",
    )
    inject("device_tracker.test_bob", base_lat - 0.01, _LON, accuracy=20)  # ~1.1 km closer
    time.sleep(7)
    d1 = state(f"sensor.{SLUG}_direction")
    check(
        "Real move commits 'approaching' on a single fix (no second fix needed)",
        d1 is not None and d1["state"] == "approaching",
        d1["state"] if d1 else "missing",
    )


def test_f3_blip_preserves_streak():
    section("F3: a 1-tick dropout inside grace keeps the approaching streak")

    _STEP = 0.012  # ~1334 m closing per fix
    park(_HOME_LAT + 3 * _STEP)
    inject("device_tracker.test_bob", _HOME_LAT + 2 * _STEP, _LON, accuracy=20)
    time.sleep(7)
    inject("device_tracker.test_bob", _HOME_LAT + 1 * _STEP, _LON, accuracy=20)
    time.sleep(7)
    s_before = state(f"sensor.{SLUG}_direction")
    check(
        "Approaching committed before the blip",
        s_before is not None and s_before["state"] == "approaching",
        s_before["state"] if s_before else "missing",
    )

    # The blip: one tick with no GPS fix → _invalidate → display grace.
    blip("device_tracker.test_bob")
    time.sleep(7)
    s_blip = state(f"sensor.{SLUG}_direction")
    check(
        "Direction not reset to stationary by the 1-tick blip (held in grace)",
        s_blip is not None and s_blip["state"] != "stationary",
        s_blip["state"] if s_blip else "missing",
    )

    # ONE real fix after the dropout: Bob's fix list survived it, so the fix gives a rate
    # and Direction stays approaching, never reset to 'unknown' or 'stationary'.
    inject("device_tracker.test_bob", _HOME_LAT, _LON, accuracy=20)
    time.sleep(7)
    s_after = state(f"sensor.{SLUG}_direction")
    check(
        "Approaching kept on the FIRST fix after the blip",
        s_after is not None and s_after["state"] == "approaching",
        s_after["state"] if s_after else "missing",
    )


def test_f4_approach_speed_raw_not_inflated():
    section("F4: approach_speed is never inflated by GPS noise, not clamped, and raw")

    # Part A — NOISY approach. acc=150 → noise line 300 m per side. Bob closes ~890 m/fix
    # (0.008°). The shown speed must never exceed the TRUE injected rate (step / measured
    # interval between injects, ~457 km/h at 7 s) plus a small timing margin — e.g. a delta
    # divided by a tick-shortened interval (the 611 km/h bug) would — and must be non-zero
    # (noise does not invalidate the pair).
    step_m = 0.008 * 111_195  # metres per 0.008° of latitude
    park(53.44, accuracy=150)
    t_prev = time.monotonic()
    noisy: list[tuple[float, float]] = []  # (shown speed, true injected rate)
    for lat in (53.432, 53.424, 53.416, 53.408, 53.400):
        inject("device_tracker.test_bob", lat, _LON, accuracy=150)
        t_now = time.monotonic()
        true_kmh = step_m / (t_now - t_prev) * 3.6
        t_prev = t_now
        time.sleep(7)
        v = _speed()
        if v is not None:
            noisy.append((v, true_kmh))
    detail = ", ".join(f"{v:.0f}/{t:.0f}" for v, t in noisy) + " km/h (shown/true)"
    check(
        "Noisy approach never shows more than the true injected rate (+10% timing margin)",
        bool(noisy) and all(v <= t * 1.1 for v, t in noisy),
        detail if noisy else "no samples",
    )
    check(
        "Noisy approach still shows a non-zero speed (pair not invalidated)",
        bool(noisy) and max(v for v, _ in noisy) > 0.0,
        detail if noisy else "no samples",
    )

    # Part B — GENUINE steady approach. acc=20, ~244 m/fix (0.0022°) every 7 s (~125 km/h)
    # for 18 fixes (> 120 s): the slope window then holds only this drive, so the shown speed
    # is the true rate. Proves there is no km/h clamp and nothing subtracted.
    lat = 53.40
    inject("device_tracker.test_alice", _HOME_LAT, _LON, accuracy=20)
    t0 = time.monotonic()
    for _ in range(18):
        lat -= 0.0022
        inject("device_tracker.test_alice", _HOME_LAT, _LON, accuracy=20)
        inject("device_tracker.test_bob", lat, _LON, accuracy=20)
        time.sleep(7)
    true_kmh = 18 * 0.0022 * 111_195 / (time.monotonic() - t0) * 3.6
    v = _speed()
    check(
        f"Steady fast approach shows the true rate {true_kmh:.0f} km/h (+-10%)",
        v is not None and abs(v - true_kmh) <= 0.1 * true_kmh,
        f"{v:.0f} km/h" if v is not None else "missing",
    )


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
    print("\nEntity Distance Smoke Tests — direction/approaching/speed on a real drive")
    print(f"HA: {HA}  slug: {SLUG}\n")

    test_sensors_available()
    test_f1_approaching_holds_across_fixless_timer_tick()
    test_f2_first_fix_commits_noise_does_not()
    test_f3_blip_preserves_streak()
    test_f4_approach_speed_raw_not_inflated()

    ok = summary()
    sys.exit(0 if ok else 1)
