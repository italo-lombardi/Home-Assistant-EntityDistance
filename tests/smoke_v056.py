#!/usr/bin/env python3
"""Smoke test for zone non-fix writes (live HTTP).

  ZONE-WRITE   on the tracker<->zone pair, an attribute-only zone.home write (and an
               occupancy change) between two Alice fixes is not a position fix: Direction
               and Approach Speed are unchanged by it (was: re-ran direction -> stationary
               and re-stamped the speed baseline). The next real Alice fix gives a speed
               no higher than the true distance / time since the previous Alice fix.

Uses the "Test Alice & Home" entry (see smoke_v053). The Alice tracker state and
zone.home are restored afterwards. Run time ~4 minutes.

    python3 tests/smoke_v056.py
"""

import statistics
import sys
import time

from smoke_v053 import (
    ALICE,
    ENTRY_ZONE,
    FAIL,
    PASS,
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
from smoke_v055 import kmh

ZONE = "zone.home"
_STEP = 0.0009  # ~100 m of latitude


def _write_zone(st: str, attrs: dict):
    api(f"/states/{ZONE}", method="POST", data={"state": st, "attributes": attrs})


def test_zone_write(zone: Entry, orig_zone: dict) -> None:
    section("ZONE-WRITE: zone.home writes between Alice fixes are not position fixes")
    direction = zone.one(r"^sensor\..*_direction(_\d+)?$")
    speed = zone.one(r"^sensor\..*_approach_speed(_\d+)?$")
    settle = float(state(zone.settings)["attributes"]["debounce_s"]) + 3
    home = orig_zone["attributes"]
    near = home["latitude"] + 0.001  # ~110 m north of the zone centre
    lon = home["longitude"]
    # Warm-up: park Alice near home for > 120 s so older fixes (the fixture parks her ~5 km
    # away) have left the slope window, then one diverging move. The first fix may be
    # ignored (5 km within seconds of the last one is over Max speed 1000 km/h); 20 s later
    # the jump is plausible and accepted.
    inject(ALICE, near, lon)
    time.sleep(settle + 20)
    inject(ALICE, near, lon)
    time.sleep(125)
    inject(ALICE, near, lon)
    t1 = time.time()
    time.sleep(10)
    inject(ALICE, near + _STEP, lon)
    t2 = time.time()
    got = wait_for(lambda: value(direction) == "diverging", settle + 10)
    check("Alice moving away -> diverging", got, value(direction))
    d0, s0 = value(direction), value(speed)

    time.sleep(20)
    _write_zone(orig_zone["state"], {**home, "device_trackers": ["smoke.v056"]})
    time.sleep(settle)
    check(
        "direction unchanged after attribute-only zone write",
        value(direction) == d0,
        f"{d0} -> {value(direction)}",
    )
    check(
        "approach speed unchanged after attribute-only zone write",
        value(speed) == s0,
        f"{s0} -> {value(speed)}",
    )

    _write_zone(str(int(orig_zone["state"]) + 1), home)
    time.sleep(settle)
    check(
        "direction unchanged after zone occupancy change",
        value(direction) == d0,
        f"{d0} -> {value(direction)}",
    )
    check(
        "approach speed unchanged after zone occupancy change",
        value(speed) == s0,
        f"{s0} -> {value(speed)}",
    )

    time.sleep(5)
    inject(ALICE, near + 2 * _STEP, lon)
    t3 = time.time()
    # Approach Speed is the least-squares slope over Alice's last 120 s of fixes.
    fit = statistics.linear_regression([t1, t2, t3], [0, 100, 200]).slope
    bound = fit * 3.6 * 1.25  # 1.25 = timing slack
    got = wait_for(lambda: (num(speed) or 0) > 0 and value(direction) == "diverging", settle + 10)
    s = kmh(speed)
    check("next Alice fix still diverging", got, value(direction))
    check(f"speed sane (0 < v <= {bound:.1f} km/h)", s is not None and 0 < s <= bound, s)


def main() -> int:
    print("\nEntity Distance smoke — zone non-fix writes")
    orig = {e: state(e) for e in (ALICE, ZONE)}
    try:
        test_zone_write(Entry(ENTRY_ZONE), orig[ZONE])
    finally:
        section("Restore")
        for e, st in orig.items():
            if st:
                api(
                    f"/states/{e}",
                    method="POST",
                    data={"state": st["state"], "attributes": st["attributes"]},
                )
        print("  Alice tracker and zone.home restored")
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{PASS if not failed else FAIL}  {len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
