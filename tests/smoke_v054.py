#!/usr/bin/env python3
"""Smoke tests for PR #87 — Last Update survives a restart; zone attribute-only writes don't count.

  ZONE  attribute-only writes to zone.home (state unchanged, as HA does at boot when it
        re-adds every tracker to device_trackers) leave the zone side's Update Count
        and Last Update unchanged (since PR #89: Last Update too). Control: an occupancy (state)
        change DOES count, so the check has teeth.
  LU    a tracker's Last Update is shown again after an HA restart, before it reports
        (was `unknown` until the next report). HA's own post-boot re-write of the tracker
        counts as an update by design; then Last Update must equal that write's time.

Two phases, because the dev HA has no watchdog and must be restarted from outside:

    python3 tests/smoke_v054.py prime     # ZONE checks + record Alice's Last Update
    <restart HA, see ha_docker_deploy>    # do NOT inject device_tracker.test_alice
    python3 tests/smoke_v054.py verify    # LU check

Requirements: same as smoke_v053 (HA_TOKEN, entry "Test Alice & Home").
"""

from datetime import datetime
import json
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

STASH = "/tmp/smoke_v054_state.json"
ZONE = "zone.home"


def _write_zone(st: str, attrs: dict):
    api(f"/states/{ZONE}", method="POST", data={"state": st, "attributes": attrs})


def prime(zone: Entry) -> None:
    count = zone.one(r"update_count.*_home(_\d+)?$")
    last = zone.one(r"last_update_home(_\d+)?$")
    debounce = float(state(zone.settings)["attributes"]["debounce_s"])
    settle = debounce + 3
    orig = state(ZONE)
    try:
        section("ZONE: attribute-only zone writes are not counted")
        c0, lu0 = num(count), value(last)
        for i in range(5):
            _write_zone(orig["state"], {**orig["attributes"], "device_trackers": [f"smoke.{i}"]})
        time.sleep(settle)
        check(
            "zone Update Count unchanged after 5 attribute-only writes",
            num(count) == c0,
            f"{c0} -> {num(count)}",
        )
        check("zone Last Update unchanged too", value(last) == lu0, f"{lu0} -> {value(last)}")

        section("ZONE control: an occupancy change counts")
        _write_zone(str(int(orig["state"]) + 1), orig["attributes"])
        time.sleep(settle)
        check(
            "zone Update Count +1 on a state change", num(count) == c0 + 1, f"{c0} -> {num(count)}"
        )
        check("zone Last Update moves on a state change", value(last) != lu0, value(last))
    finally:
        _write_zone(orig["state"], orig["attributes"])

    section("LU prime: record Alice's Last Update before the restart")
    alice_lu = zone.one(r"last_update_test_alice(_\d+)?$")
    before = value(alice_lu)
    inject(ALICE, 53.3498)
    got = wait_for(lambda: value(alice_lu) not in (before, "unknown", "unavailable"), settle + 10)
    check("Alice Last Update set", got, value(alice_lu))
    time.sleep(settle)  # the store is written by the recalculation that follows
    with open(STASH, "w") as f:
        json.dump({"entity": alice_lu, "value": value(alice_lu)}, f)
    print(
        f"\n  recorded {alice_lu} = {value(alice_lu)} -> {STASH}; now restart HA, then run verify"
    )


def verify() -> None:
    section("LU: Last Update restored after restart, before any new report")
    with open(STASH) as f:
        want = json.load(f)
    # Read as soon as the sensor exists: the value restored at boot, before any report
    # (`unknown` here means the restore failed).
    got = wait_for(lambda: value(want["entity"]) not in ("missing", "unavailable"), 90) and value(
        want["entity"]
    )
    # HA itself re-writes device_tracker.test_alice after boot (restore + in_zones, ~30 s
    # in). Entity Distance counts HA's own writes as updates (by design), so if one landed
    # before the read, Last Update is that write's time, not the pre-restart value.
    tracker = state(ALICE) or {}
    rewritten = False
    try:
        lu = datetime.fromisoformat(got)
        rewritten = lu > datetime.fromisoformat(want["value"]) and (
            abs((lu - datetime.fromisoformat(tracker["last_updated"])).total_seconds()) <= 2
        )
    except (KeyError, TypeError, ValueError):
        pass
    check(
        "Alice Last Update equals pre-restart value (or HA's own post-boot write)",
        got == want["value"] or rewritten,
        f"want {want['value']} got {got} (tracker last_updated {tracker.get('last_updated')})",
    )


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else ""
    if phase not in ("prime", "verify"):
        print(__doc__)
        return 2
    print(f"\nEntity Distance PR #87 smoke — {phase}")
    if phase == "prime":
        prime(Entry(ENTRY_ZONE))
    else:
        verify()
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{PASS if not failed else FAIL}  {len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
