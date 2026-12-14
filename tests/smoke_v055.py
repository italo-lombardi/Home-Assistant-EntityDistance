#!/usr/bin/env python3
"""Smoke test for ETA_MIN_SPEED_KMH — ETA is unknown below walking pace (live HTTP).

  ETA-SLOW  Bob closes ~100 m on Alice over ~7 min (raw ~0.85 km/h, < 1 km/h):
            Direction approaching, Approach Speed > 0, ETA `unknown` (was ~4 h before).
            Since 0.5.2 the first fix of a device after an HA restart shows speed/ETA
            unknown by design, and a sub-threshold fix only commits Stationary once its
            baseline is >= 54 s old: the warm-up gives both trackers real fixes and parks
            them until Stationary commits, so the measured fix is a genuine change from
            Stationary over a known ~7 min baseline (100 m > the 80 m confident cutoff at
            acc=10, so it commits on that one fix).
  ETA-REAL  control: Bob then closes ~100 m in ~20 s (~15 km/h): ETA is a number,
            so the check has teeth.

Uses the "Alice & Bob (2 entities)" entry (see smoke_v053); tracker states are restored.
Run time ~9 minutes.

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
        # Warm-up: fix 1 may be a device's first since an HA restart (speed unknown, only
        # seeds); fix 2 seeds the baseline if fix 1 was a teleport; fix 3, > 54 s later
        # with ~0 delta, commits Stationary. Both report each time (no still-partner hold).
        for wait in (debounce + 3, debounce + 60, debounce + 3):
            inject(ALICE, _A_LAT)
            inject(BOB, far)
            time.sleep(wait)
        check(
            "warm-up: parked pair is stationary", value(direction) == "stationary", value(direction)
        )
        dist_before = num(pair.distance)

        section("ETA-SLOW: 100 m in ~7 min is walking-pace jitter -> ETA unknown")
        time.sleep(420)
        inject(BOB, far - _STEP)
        # Wait for THIS fix's calc (distance drops ~100 m), not a stale direction.
        got = wait_for(
            lambda: (
                (num(pair.distance) or dist_before) < dist_before - 50
                and value(direction) == "approaching"
            ),
            debounce + 15,
        )
        check(
            "direction approaching",
            got,
            f"{value(direction)} dist {dist_before} -> {value(pair.distance)}",
        )
        s = kmh(speed)
        check("approach speed below 1 km/h but shown", s is not None and 0 < s < 1, f"{s} km/h")
        check("ETA unknown", value(eta) in UNSET, value(eta))

        section("ETA-REAL control: 100 m in ~20 s -> ETA is a number")
        time.sleep(20)
        inject(BOB, far - 2 * _STEP)
        ok = wait_for(lambda: num(eta) is not None and (kmh(speed) or 0) >= 1, debounce + 15)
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
