#!/usr/bin/env python3
"""Smoke test for ETA_MIN_SPEED_KMH — no ETA below walking pace (live HTTP).

  ETA-SLOW  Bob closes ~100 m on Alice over ~7 min (~0.85 km/h). Since 0.5.2 the 1 km/h
            floor is part of the Stationary line (slower is drift, not travel): Direction
            stationary, Approach Speed 0, ETA `unknown` (was ~4 h before 0.5.0).
  ETA-REAL  control: Bob then closes another ~100 m in ~20 s: the slope over his fixes is
            above 1 km/h, so Direction approaching and ETA is a number (the check has
            teeth).

Uses the "Alice & Bob (2 entities)" entry (see smoke_v053); tracker states are restored.
Run time ~10 minutes.

    python3 tests/smoke_v055.py
"""

import sys
import time

from smoke_v053 import (
    ALICE,
    BOB,
    ENTRY_PAIR,
    FAIL,
    PASS,
    UNSET,
    Entry,
    api,
    check,
    inject,
    num,
    results,
    section,
    state,
    value,
    wait_for,
)

_A_LAT = 53.3498
_STEP = 0.0009  # ~100 m of latitude
# The entity's display unit may be overridden (the dev HA shows mph): compare in km/h.
_TO_KMH = {"km/h": 1.0, "mph": 1.609344, "m/s": 3.6}


def kmh(entity_id):
    v = num(entity_id)
    return None if v is None else v * _TO_KMH[state(entity_id)["attributes"]["unit_of_measurement"]]


def main() -> int:
    print("\nEntity Distance smoke — ETA floor (ETA_MIN_SPEED_KMH = 1 km/h)")
    pair = Entry(ENTRY_PAIR)
    eta = pair.one(r"^sensor\..*_estimated_arrival_time(_\d+)?$")
    speed = pair.one(r"^sensor\..*_approach_speed(_\d+)?$")
    direction = pair.one(r"^sensor\..*_direction(_\d+)?$")
    debounce = float(state(pair.settings)["attributes"]["debounce_s"])
    orig = {e: state(e) for e in (ALICE, BOB)}
    far = _A_LAT + 50 * _STEP  # ~5 km away
    try:
        # Warm-up: fix 1 may be a device's first since an HA restart (speed unknown); fix 3
        # comes > 120 s after it, so older fixes (another smoke's) have left the slope
        # window. Parked, so Stationary.
        for wait in (debounce + 3, debounce + 120, debounce + 3):
            inject(ALICE, _A_LAT)
            inject(BOB, far)
            time.sleep(wait)
        check(
            "warm-up: parked pair is stationary", value(direction) == "stationary", value(direction)
        )
        dist_before = num(pair.distance)

        section("ETA-SLOW: 100 m in ~7 min is walking-pace drift -> Stationary, ETA unknown")
        time.sleep(420)
        inject(BOB, far - _STEP)
        # Wait for THIS fix's calc (distance drops ~100 m).
        got = wait_for(
            lambda: (num(pair.distance) or dist_before) < dist_before - 50, debounce + 15
        )
        check("slow fix applied", got, f"dist {dist_before} -> {value(pair.distance)}")
        check("direction stationary (< 1 km/h)", value(direction) == "stationary", value(direction))
        check("approach speed 0", kmh(speed) == 0, value(speed))
        check("ETA unknown", value(eta) in UNSET, value(eta))

        section("ETA-REAL control: 100 m in ~20 s -> ETA is a number")
        time.sleep(20)
        inject(BOB, far - 2 * _STEP)
        ok = wait_for(
            lambda: (
                value(direction) == "approaching"
                and num(eta) is not None
                and (kmh(speed) or 0) >= 1
            ),
            debounce + 15,
        )
        check("ETA set for a real approach", ok, f"eta={value(eta)} speed={value(speed)}")
    finally:
        section("Restore")
        for e, st in orig.items():
            if st:
                api(
                    f"/states/{e}",
                    method="POST",
                    data={"state": st["state"], "attributes": st["attributes"]},
                )
        print("  trackers restored")
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{PASS if not failed else FAIL}  {len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
