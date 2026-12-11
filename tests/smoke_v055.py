#!/usr/bin/env python3
"""Smoke test for ETA_MIN_SPEED_KMH — ETA is unknown below walking pace (live HTTP).

  ETA-SLOW  Bob closes ~100 m on Alice over ~6 min (< 1 km/h after the noise budget):
            Direction approaching, Approach Speed > 0, ETA `unknown` (was ~4 h before).
  ETA-REAL  control: Bob then closes ~100 m in ~20 s (~15 km/h): ETA is a number,
            so the check has teeth.

Uses the "Alice & Bob (2 entities)" entry (see smoke_v053); tracker states are restored.
Run time ~7 minutes.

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
        # Warm-up: right after an HA restart the first fixes only seed baselines.
        inject(ALICE, _A_LAT)
        inject(BOB, far)
        time.sleep(debounce + 30)
        inject(ALICE, _A_LAT)
        inject(BOB, far)
        time.sleep(debounce + 3)
        inject(BOB, far)  # baseline at ~5 km
        time.sleep(debounce + 3)

        section("ETA-SLOW: 100 m in ~6 min is walking-pace jitter -> ETA unknown")
        time.sleep(360)
        inject(BOB, far - _STEP)
        got = wait_for(lambda: value(direction) == "approaching", debounce + 15)
        dist = pair.distance
        check(
            "direction approaching",
            got,
            f"{value(direction)} dist={value(dist)} attrs={state(dist)['attributes'] if state(dist) else None}",
        )
        s = num(speed)
        check("approach speed below 1 km/h but shown", s is not None and 0 < s < 1, s)
        check("ETA unknown", value(eta) in UNSET, value(eta))

        section("ETA-REAL control: 100 m in ~20 s -> ETA is a number")
        time.sleep(20)
        inject(BOB, far - 2 * _STEP)
        ok = wait_for(lambda: num(eta) is not None and (num(speed) or 0) >= 1, debounce + 15)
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
