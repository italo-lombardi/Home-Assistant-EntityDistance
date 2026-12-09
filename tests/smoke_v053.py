#!/usr/bin/env python3
"""Smoke tests for Entity Distance 0.5.0 — K51, ED-B13, K06, K12, K17/K28 (live HTTP).

Covered (all against the live dev HA, through the real state machine + options flow):
  K51    the per-pair Settings sensor exposes entity_a / entity_b equal to the pair's
         entities (also while the pair's numeric sensors are unavailable).
  K06    a plain (non-Companion) tracker's injected `speed` attribute leaves GPS Speed
         `unknown`: the unit is only trusted for mobile_app trackers or once learned
         from real movement.
  ED-B13 one impossible-jump fix (300 km in one step, default max_speed 1000 km/h) is
         rejected for a tracker<->zone pair and for a tracker<->tracker pair alike:
         the distance holds its last value instead of jumping. A control run with the
         filter disabled shows the same jump IS accepted (so the check has teeth).
  K12    sparse real fix: a phone silent past a fix-less 1-minute timer tick, then a
         2.5 km move (~250 km/h or less) is NOT falsely rejected. Shortened variant of
         a 10-minute silence: the bug divided the jump by the seconds since the tick.
  K17    Last Seen Together `apart_duration_s` is 0.0 inside the grace window and the
         real time apart once grace has expired (was stuck at 0.0).
  K28    the per-pair binary sensors go `unavailable` with the numeric ones once the
         grace window has expired.

Not covered here: the Companion (mobile_app) m/s -> km/h conversion of K06 — a plain
injected tracker can never be a mobile_app registry entity, and registering one would
leave a permanent entry in the shared HA; that path is covered by the unit tests.

Options are changed ONLY through the entity_distance options flow API, on the
"Alice & Bob (2 entities)" entry (max_speed_kmh=1000, grace_window_s=60), and the
original values plus both tracker states are restored in a finally block.

Usage:
    python3 tests/smoke_v053.py          # ~6 minutes (waits for a 1-min tick + 60 s grace)

Requirements:
    - HA running at http://localhost:8123
    - Long-lived token in HA_TOKEN env var: export HA_TOKEN=<your-token>
    - config entries titled "Alice & Bob (2 entities)" (device_tracker.test_alice +
      device_tracker.test_bob) and "Test Alice & Home" (device_tracker.test_alice +
      zone.home). Entity ids are discovered per entry, so _2/_3 suffixes do not matter.
    - Nothing else may inject into device_tracker.test_alice / test_bob meanwhile.
"""

import json
import os
import random as _random
import re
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
ENTRY_PAIR = "Alice & Bob (2 entities)"
ENTRY_ZONE = "Test Alice & Home"
ALICE = "device_tracker.test_alice"
BOB = "device_tracker.test_bob"

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
UNSET = ("unknown", "unavailable")

_LON = -6.2603
_A_LAT = 53.3498
_B_LAT = 53.3499  # ~11 m from Alice
_JUMP_DEG = 2.7  # ~300 km
OPTION_KEYS = (
    "zone_very_near_m",
    "zone_near_m",
    "zone_mid_m",
    "zone_far_m",
    "proximity_zone",
    "max_accuracy_m",
    "debounce_s",
    "grace_window_s",
    "max_speed_kmh",
    "require_reliable",
    "min_updates_reliable",
    "resync_silence_s",
    "resync_hold_s",
    "altitude_aligned_threshold_m",
    "max_vertical_accuracy_m",
)

results: list[tuple[str, bool, str]] = []
_nudge = _random.randint(10000, 99999)


def api(path, method="GET", data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(f"{HA}/api{path}", headers=HEADERS, method=method, data=body)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def template(tpl: str) -> str:
    body = json.dumps({"template": tpl}).encode()
    req = urllib.request.Request(f"{HA}/api/template", headers=HEADERS, method="POST", data=body)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode()


def state(entity_id):
    try:
        return api(f"/states/{entity_id}")
    except Exception:  # noqa: BLE001 - missing entity reads as None
        return None


def value(entity_id):
    s = state(entity_id)
    return s["state"] if s else "missing"


def num(entity_id):
    try:
        return float(value(entity_id))
    except ValueError:
        return None


def inject(entity_id, lat, lon=_LON, accuracy=10, **extra):
    global _nudge
    _nudge += 1
    attrs = {
        "latitude": lat + _nudge * 1e-10,  # < 1 m of jitter: a unique state per call
        "longitude": lon,
        "gps_accuracy": accuracy,
        "source_type": "gps",
        **extra,
    }
    api(f"/states/{entity_id}", method="POST", data={"state": "not_home", "attributes": attrs})


def wait_for(predicate, timeout, interval=1.0):
    """Poll predicate() until truthy; return its last value (falsy on timeout)."""
    end = time.time() + timeout
    while True:
        try:
            got = predicate()
        except Exception:  # noqa: BLE001 - entity reloading
            got = None
        if got or time.time() >= end:
            return got
        time.sleep(interval)


def check(name, condition, detail=""):
    ok = bool(condition)
    results.append((name, ok, detail))
    print(f"  {PASS if ok else FAIL}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def section(title):
    print(f"\n{'─' * 60}\n  {title}\n{'─' * 60}")


# ── entity discovery (per config entry, immune to _2/_3 suffixes) ─────────────


class Entry:
    def __init__(self, title):
        self.title = title
        entries = [
            e
            for e in api("/config/config_entries/entry")
            if e["domain"] == "entity_distance" and e["title"] == title
        ]
        assert len(entries) == 1, f"expected exactly one entry titled {title!r}"
        self.entry_id = entries[0]["entry_id"]
        safe = title.replace("'", "\\'")
        self.entities = json.loads(
            template(f"{{{{ integration_entities('{safe}') | list | tojson }}}}")
        )

    def find(self, pattern):
        hits = [e for e in self.entities if re.search(pattern, e)]
        assert hits, f"{self.title}: no entity matches {pattern}"
        return hits

    def one(self, pattern):
        hits = self.find(pattern)
        assert len(hits) == 1, f"{self.title}: {pattern} matched {hits}"
        return hits[0]

    @property
    def settings(self):  # the per-pair one (group-level sensors carry no entity_a)
        for e in self.find(r"^sensor\.(?!entity_distance_).*_settings(_\d+)?$"):
            return e

    @property
    def distance(self):
        return self.one(r"^sensor\..*(?<!min)_distance(_\d+)?$")

    @property
    def in_proximity(self):
        return self.one(r"^binary_sensor\..*_in_proximity(_\d+)?$")

    @property
    def last_seen_together(self):
        return self.one(r"^sensor\..*_last_seen_together(_\d+)?$")


# ── options flow ───────────────────────────────────────────────────────────────


def current_options(entry: Entry) -> dict:
    attrs = state(entry.settings)["attributes"]
    return {k: attrs[k] for k in OPTION_KEYS}


def set_options(entry: Entry, values: dict):
    """Run the options flow, finishing with `values` (full set: form defaults are NOT current)."""
    flow = api(
        "/config/config_entries/options/flow", method="POST", data={"handler": entry.entry_id}
    )
    for _ in range(5):
        if flow["type"] != "form":
            break
        data = {}
        for field in flow["data_schema"]:
            name = field["name"]
            data[name] = True if name == "show_advanced" else values[name]
        flow = api(
            f"/config/config_entries/options/flow/{flow['flow_id']}", method="POST", data=data
        )
    assert flow["type"] == "create_entry", flow
    want = {k: values[k] for k in ("max_speed_kmh", "grace_window_s")}

    def applied():
        a = state(entry.settings)["attributes"]
        return all(float(a.get(k, -1)) == float(v) for k, v in want.items())

    assert wait_for(applied, 30, 1), "options not applied"
    time.sleep(8)  # entry reload: entities re-register, pair re-validates on the next fix


# ── sections ───────────────────────────────────────────────────────────────────


def test_k51_settings_entities(pair: Entry, zone: Entry):
    section("K51: per-pair Settings sensor exposes entity_a / entity_b")
    for entry, want in ((pair, (ALICE, BOB)), (zone, (ALICE, "zone.home"))):
        a = state(entry.settings)["attributes"]
        check(
            f"{entry.title}: settings entity_a/entity_b == pair entities",
            (a.get("entity_a"), a.get("entity_b")) == want,
            f"{a.get('entity_a')} / {a.get('entity_b')}",
        )


def test_k06_speed_unknown(pair: Entry):
    section("K06: injected speed on a plain tracker leaves GPS Speed unknown")
    inject(ALICE, _A_LAT, speed=5.0)
    inject(BOB, _B_LAT, speed=3.0)
    time.sleep(8)  # debounce 5 s
    for ent in pair.find(r"^sensor\..*_gps_speed_"):
        check(
            f"{ent} unknown (non-Companion unit not trusted)", value(ent) == "unknown", value(ent)
        )


def _jump_rejected(label, dist_entity, mover, base_lat, near_m, jump_lon=_LON, expect_held=True):
    """Settle `mover` at base, wait >5 s (the filter ignores shorter gaps), jump 300 km."""
    # The mover may come from far away (earlier sections): the filter itself rejects that
    # move until it is physically plausible (<= 1000 km/h), re-evaluated only on a
    # recalculation — so re-send the fix until the pair has accepted it.
    settled = None
    for _ in range(8):
        inject(mover, base_lat, jump_lon)
        settled = wait_for(
            lambda: (
                (num(dist_entity) is not None and num(dist_entity) < near_m) and num(dist_entity)
            ),
            6,
        )
        if settled:
            break
    if not check(f"{label}: pair settled near ({near_m:.0f} m)", settled, str(settled)):
        return  # never settled: FAIL recorded, nothing meaningful to compare against
    time.sleep(8)
    inject(mover, base_lat + _JUMP_DEG, jump_lon)
    time.sleep(8)
    after = num(dist_entity)
    if expect_held:
        check(
            f"{label}: 300 km jump rejected, distance holds",
            after is not None and abs(after - settled) < 1.0,
            f"{settled} -> {after}",
        )
    else:
        check(
            f"{label}: control (filter off) accepts the 300 km jump",
            after is not None and after > 100000,
            f"{settled} -> {after}",
        )


def test_ed_b13_zone_pair(zone: Entry):
    section("ED-B13: tracker<->zone pair rejects an impossible jump (default 1000 km/h)")
    a = state(zone.settings)["attributes"]
    check(
        "zone pair uses the default max_speed 1000",
        float(a["max_speed_kmh"]) == 1000.0,
        str(a["max_speed_kmh"]),
    )
    home = state("zone.home")["attributes"]
    near = home["latitude"] + 0.001  # ~110 m north of the zone centre
    inject(ALICE, near, home["longitude"])
    _jump_rejected("tracker<->zone", zone.distance, ALICE, near, 1000, jump_lon=home["longitude"])
    # A plausible move afterwards is accepted again (pair not stuck).
    inject(ALICE, near + 0.0005, home["longitude"])
    moved = wait_for(
        lambda: (num(zone.distance) or 0) > 0 and abs(num(zone.distance) - 160) < 80, 15
    )
    check("tracker<->zone: later plausible fix accepted", moved, str(num(zone.distance)))


def test_ed_b13_tracker_pair(pair: Entry):
    section("ED-B13: tracker<->tracker pair behaves the same")
    inject(ALICE, _A_LAT)
    _jump_rejected("tracker<->tracker", pair.distance, BOB, _B_LAT, 100)
    inject(BOB, _B_LAT)
    wait_for(lambda: (num(pair.distance) or 1e9) < 100, 20)


def test_k12_sparse_fix(pair: Entry):
    section("K12: sparse real fix after a fix-less timer tick is not rejected")
    inject(ALICE, _A_LAT)
    inject(BOB, _B_LAT)
    t_fix = time.time()
    time.sleep(8)
    dist = pair.distance

    def reported():
        # Only a few sensors rewrite their state on a fix-less tick; Last Seen Together
        # (a timestamp that moves while the pair is together) always does.
        return state(pair.last_seen_together)["last_updated"]

    last = reported()
    tick = None
    while time.time() - t_fix < 130:
        time.sleep(1)
        now = reported()
        if now != last:
            last = now
            if time.time() - t_fix >= 30:  # a fix-less timer tick, long after our fix
                tick = time.time()
                break
    check(
        "a fix-less 1-minute tick observed",
        tick is not None,
        f"{tick - t_fix:.0f}s after fix" if tick else "none within 130 s",
    )
    if tick is None:
        return
    time.sleep(max(0.0, 6 - (time.time() - tick)))
    inject(BOB, _B_LAT + 0.0225)  # ~2.5 km: ~300 km/h or less over >= 36 s, ~1500 km/h over 6 s
    moved = wait_for(lambda: 2000 < (num(dist) or 0) < 3000 and num(dist), 20)
    check("2.5 km move 6 s after a tick accepted (not speed_filter)", moved, str(num(dist)))
    time.sleep(12)  # return is only plausible > 9 s after the accepted move (1000 km/h)
    inject(BOB, _B_LAT)
    back = wait_for(lambda: (num(dist) or 1e9) < 100 and num(dist), 20)
    check("pair back together", back, str(num(dist)))


def test_k17_k28_availability(pair: Entry):
    section("K17/K28: grace expiry (60 s) — distance, binary sensors, apart_duration_s")
    inject(ALICE, _A_LAT)
    inject(BOB, _B_LAT)
    ok = wait_for(lambda: value(pair.in_proximity) == "on", 25)
    check("pair in proximity before the outage", ok, value(pair.in_proximity))
    api(f"/states/{BOB}", method="POST", data={"state": "unavailable", "attributes": {}})
    t0 = time.time()
    time.sleep(8)
    attrs = state(pair.last_seen_together)["attributes"]
    check(
        "inside grace: distance still shown", num(pair.distance) is not None, value(pair.distance)
    )
    check("inside grace: apart_duration_s == 0.0", attrs.get("apart_duration_s") == 0.0, str(attrs))
    gone = wait_for(lambda: value(pair.distance) == "unavailable", 150, 3)
    check("past grace: distance unavailable", gone, f"{time.time() - t0:.0f}s after outage")
    check(
        "past grace (K28): In Proximity unavailable",
        value(pair.in_proximity) == "unavailable",
        value(pair.in_proximity),
    )
    apart = state(pair.last_seen_together)["attributes"].get("apart_duration_s")
    check(
        "past grace (K17): apart_duration_s is the real gap (~grace length)",
        isinstance(apart, float) and 50.0 <= apart <= 300.0,
        str(apart),
    )
    sa = state(pair.settings)
    check(
        "past grace (K51): settings still available with entity_a/entity_b",
        sa["state"] != "unavailable"
        and (sa["attributes"].get("entity_a"), sa["attributes"].get("entity_b")) == (ALICE, BOB),
        f"{sa['state'][:20]} {sa['attributes'].get('entity_a')} {sa['attributes'].get('entity_b')}",
    )
    inject(BOB, _B_LAT)
    back = wait_for(lambda: num(pair.distance) is not None and num(pair.distance) < 100, 25)
    check("pair recovers after the outage", back, value(pair.distance))


def summary():
    section("Summary")
    passed = sum(1 for _, ok, _ in results if ok)
    failed = [(n, d) for n, ok, d in results if not ok]
    print(f"\n  {passed}/{len(results)} passed")
    if failed:
        print("\n  FAILURES:")
        for n, d in failed:
            print(f"    {FAIL}  {n}  [{d}]")
    print()
    return not failed


def main() -> int:
    print("\nEntity Distance 0.5.0 Smoke Tests — K51, K06, ED-B13, K12, K17/K28")
    pair, zone = Entry(ENTRY_PAIR), Entry(ENTRY_ZONE)
    orig_opts = current_options(pair)
    orig_trackers = {e: state(e) for e in (ALICE, BOB)}
    print(f"HA: {HA}  entries: {pair.entry_id}, {zone.entry_id}")
    opts_changed = False
    try:
        test_k51_settings_entities(pair, zone)
        test_k06_speed_unknown(pair)
        test_ed_b13_zone_pair(zone)

        section("ED-B13 control: filter disabled (max_speed_kmh=0) accepts the same jump")
        assert float(orig_opts["max_speed_kmh"]) == 0.0, "fixture expects the pair entry unfiltered"
        inject(ALICE, _A_LAT)
        _jump_rejected("tracker<->tracker", pair.distance, BOB, _B_LAT, 100, expect_held=False)
        inject(BOB, _B_LAT)
        wait_for(lambda: (num(pair.distance) or 1e9) < 100, 20)

        opts_changed = True
        set_options(pair, {**orig_opts, "max_speed_kmh": 1000, "grace_window_s": 60})
        test_ed_b13_tracker_pair(pair)
        test_k12_sparse_fix(pair)
        test_k17_k28_availability(pair)
    finally:
        section("Restore")
        try:
            if opts_changed:
                set_options(pair, orig_opts)
                now = current_options(pair)
                check(
                    "options restored to the original values",
                    all(
                        now[k] == orig_opts[k]
                        if k == "proximity_zone"
                        else float(now[k]) == float(orig_opts[k])
                        for k in OPTION_KEYS
                    ),
                    f"max_speed {now['max_speed_kmh']}, grace {now['grace_window_s']}",
                )
        finally:
            for ent, snap in orig_trackers.items():
                if snap:
                    api(
                        f"/states/{ent}",
                        method="POST",
                        data={"state": snap["state"], "attributes": snap["attributes"]},
                    )
            print("  trackers restored to their original states")
    return 0 if summary() else 1


if __name__ == "__main__":
    sys.exit(main())
