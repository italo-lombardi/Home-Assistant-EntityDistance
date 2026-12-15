#!/usr/bin/env python3
"""Smoke test for the 0.5.2 direction / speed / ETA rules (live HTTP).

Zone pair "Test Alice & Home" (Max speed > 0, fixture default 1000 km/h):
  TELEPORT   a 300 km jump a few seconds after Alice's last fix is ignored: distance,
             Direction and Approach Speed keep their last values, the pair is NOT blanked.
  LANDING    a fix half of Max speed away after ~60 s of silence (a landing after a
             flight, compressed) is accepted: distance jumps, no blank, and the speed is
             no higher than that jump over the silence (no absurd speed).

Tracker pair "Alice & Bob (2 entities)" (Max speed 0):
  FIRST-FIX  each device's last fix is saved: after an entry reload (same start-up path
             as an HA restart) Bob's first fix gives the speed over the real time since his
             last fix before the reload (not unknown, not a speed over seconds).
  RAW-SPEED  Bob drives at a steady ~36 km/h for > 2 min: Approach Speed is the true speed
             (+-10 %, nothing subtracted) and ETA = distance / speed.
  REPEAT     Bob parks and keeps re-sending the same position (the car stopped, phone still
             reporting): each re-send is a sample, so the speed drops within ~50 s and
             Direction turns Stationary (speed 0, ETA unknown) within ~2.5 min.
  AGING      (GPS silence 60 s / freeze 180 s) Bob drives away, then goes quiet while Alice
             keeps reporting: Alice's fixes do not reset Bob's motion (still diverging at
             ~60 s and ~160 s), and once Bob has been quiet for silence + freeze, Direction
             is Stationary.
  MAX-SPEED-0 a 300 km jump in ~10 s is accepted (0 = off, no hidden 1000 km/h cap).
  SILENCE    options set to GPS silence 60 s / freeze 180 s: with no update from either
             device, Direction ends Stationary, speed 0, ETA unknown, not before silence +
             freeze; today's zone times keep counting during the freeze (they grow with
             the wall clock, nothing missing, nothing doubled).

Repo files (no HA needed):
  STRINGS    the 4 rewritten help texts (max_speed_kmh, grace_window_s, resync_silence_s,
             resync_hold_s) are present in both config and options advanced steps of
             strings.json and every translations/*.json; en.json == strings.json; no locale
             falls back to the English text.

Options are changed only through the options flow API and restored, as are both tracker
states. Run time ~20 minutes.

    python3 tests/smoke_v057.py
"""

import json
from pathlib import Path
import sys
import time

from smoke_v053 import (
    _JUMP_DEG,
    ALICE,
    BOB,
    ENTRY_PAIR,
    ENTRY_ZONE,
    FAIL,
    PASS,
    UNSET,
    Entry,
    api,
    check,
    current_options,
    inject,
    num,
    results,
    section,
    set_options,
    state,
    value,
    wait_for,
)
from smoke_v055 import kmh

_A_LAT = 53.3498
_STEP = 0.0009  # ~100 m of latitude
_M_PER_DEG = 111_195.0
_TO_MIN = {"min": 1.0, "h": 60.0, "s": 1 / 60, "d": 1440.0}
_HELP_KEYS = ("max_speed_kmh", "grace_window_s", "resync_silence_s", "resync_hold_s")
_I18N = Path(__file__).resolve().parent.parent / "custom_components" / "entity_distance"


def minutes(entity_id):
    v = num(entity_id)
    return None if v is None else v * _TO_MIN[state(entity_id)["attributes"]["unit_of_measurement"]]


class Pair:
    """Entity ids of one entry's per-pair sensors."""

    def __init__(self, entry: Entry):
        self.entry = entry
        self.direction = entry.one(r"^sensor\..*_direction(_\d+)?$")
        self.speed = entry.one(r"^sensor\..*_approach_speed(_\d+)?$")
        self.eta = entry.one(r"^sensor\..*_estimated_arrival_time(_\d+)?$")
        self.distance = entry.distance
        self.settle = float(state(entry.settings)["attributes"]["debounce_s"]) + 3

    def snapshot(self):
        return {e: value(e) for e in (self.distance, self.direction, self.speed)}


def zone_minutes(entry: Entry) -> float:
    """Sum of today's per-bucket zone times (very near .. very far) in minutes."""
    ents = entry.find(r"^sensor\..*_today_(very_near|near|mid|far|very_far)_time(_\d+)?$")
    return sum(minutes(e) or 0.0 for e in ents)


def drive(p: Pair, start_lat: float, step: float, n: int):
    """Bob moves `step` degrees per fix every 10 s (Alice re-sends hers each time).

    Returns (last lat, true speed km/h from our own clock)."""
    lat, t0 = start_lat, time.time()
    for _ in range(n):
        time.sleep(10)
        lat += step
        inject(ALICE, _A_LAT)
        inject(BOB, lat)
    true_kmh = abs(step) * n * _M_PER_DEG / (time.time() - t0) * 3.6
    time.sleep(p.settle)
    return lat, true_kmh


# ── zone pair: teleport ignored, landing accepted ──────────────────────────────


def test_teleport_and_landing(z: Pair):
    section("TELEPORT / LANDING: per-device Max speed check over the device's own silence")
    max_kmh = float(state(z.entry.settings)["attributes"]["max_speed_kmh"])
    if not check("zone pair has Max speed on (> 0)", max_kmh > 0, f"{max_kmh} km/h"):
        return
    home = state("zone.home")["attributes"]
    near, lon = home["latitude"] + 0.001, home["longitude"]  # ~110 m north of the zone centre
    # Alice may come from far away: re-send until the move is plausible and accepted.
    settled, t_fix = None, 0.0
    for _ in range(12):
        inject(ALICE, near, lon)
        t_fix = time.time()
        settled = wait_for(lambda: (num(z.distance) or 1e9) < 1000 and num(z.distance), 6)
        if settled:
            break
    if not check("Alice settled ~110 m from home", settled, value(z.distance)):
        return
    time.sleep(z.settle)
    inject(ALICE, near, lon)  # a second fix: the rate is known before the jump
    t_fix = time.time()
    time.sleep(z.settle)
    before = z.snapshot()

    inject(ALICE, near + _JUMP_DEG, lon)  # ~300 km a few seconds later: impossible
    time.sleep(z.settle)
    after = z.snapshot()
    check(
        "teleport ignored: distance, direction, speed unchanged",
        after == before,
        f"{before} -> {after}",
    )
    check(
        "teleport ignored: pair not blanked",
        all(v not in UNSET for v in (after[z.distance], after[z.direction])),
        str(after),
    )

    gap = 60.0
    land_m = 0.5 * max_kmh / 3.6 * gap  # half of what Max speed allows over the silence
    time.sleep(max(0.0, t_fix + gap - time.time()))
    inject(ALICE, near + land_m / _M_PER_DEG, lon)
    elapsed = time.time() - t_fix
    got = wait_for(lambda: abs((num(z.distance) or 0) - land_m) < 0.2 * land_m, z.settle + 10)
    check(
        f"landing fix ({land_m / 1000:.1f} km after {elapsed:.0f} s) accepted",
        got,
        value(z.distance),
    )
    check("landing: pair not blanked", value(z.direction) not in UNSET, value(z.direction))
    bound = land_m / elapsed * 3.6 * 1.25  # 1.25 = timing slack
    s = kmh(z.speed)
    check(
        f"landing speed not absurd (<= {bound:.0f} km/h, the jump over the silence)",
        s is not None and s <= min(bound, max_kmh),
        f"{s} km/h",
    )


# ── tracker pair ────────────────────────────────────────────────────────────────


def test_first_fix_after_restart(p: Pair):
    section("FIRST-FIX: the last fix before a (re)start is kept at its real time")
    inject(ALICE, _A_LAT)
    inject(BOB, _A_LAT)
    t0 = time.time()
    time.sleep(p.settle)
    api(f"/config/config_entries/entry/{p.entry.entry_id}/reload", method="POST")
    wait_for(lambda: value(p.distance) != "missing" and value(p.direction) != "unavailable", 30)
    time.sleep(20)
    inject(ALICE, _A_LAT)
    inject(BOB, _A_LAT + 50 * _STEP)  # ~5 km
    real_kmh = 50 * _STEP * _M_PER_DEG / (time.time() - t0) * 3.6
    time.sleep(p.settle)
    s = kmh(p.speed)
    check(
        "first fix after the reload: diverging",
        value(p.direction) == "diverging",
        value(p.direction),
    )
    check(
        f"speed over the real time since the last fix before the reload (~{real_kmh:.0f} km/h)",
        s is not None and abs(s - real_kmh) <= 0.25 * real_kmh,
        value(p.speed),
    )


def test_raw_speed_and_repeats(p: Pair):
    section("RAW-SPEED: steady ~36 km/h for > 2 min -> Approach Speed = true speed")
    lat, true_kmh = drive(p, _A_LAT + 50 * _STEP, -_STEP, 15)
    s, eta, dist = kmh(p.speed), minutes(p.eta), num(p.distance)
    check("direction approaching", value(p.direction) == "approaching", value(p.direction))
    check(
        f"speed = true speed {true_kmh:.1f} km/h (+-10 %)",
        s is not None and abs(s - true_kmh) <= 0.1 * true_kmh,
        f"{s} km/h",
    )
    want = None if not (s and dist) else dist / (s / 3.6) / 60
    check(
        "ETA = distance / speed (+-10 %)",
        eta is not None and want is not None and abs(eta - want) <= 0.1 * want + 0.1,
        f"eta {eta} min, distance/speed {want}",
    )

    section("REPEAT: parked, same position re-sent every 10 s -> speed drops, then Stationary")
    drive_kmh, t_stop, seen = s or true_kmh, time.time(), []
    stationary = None
    for i in range(18):
        time.sleep(max(0.0, 10 - p.settle))
        inject(ALICE, _A_LAT)
        inject(BOB, lat)  # same spot (the < 1 mm nudge only makes HA write a new state)
        time.sleep(p.settle)
        seen.append(f"{time.time() - t_stop:.0f}s:{value(p.direction)}/{value(p.speed)}")
        if i == 4:
            v = kmh(p.speed)
            check(
                "repeats are samples: speed already lower ~50 s after stopping",
                v is not None and v < 0.85 * drive_kmh,
                f"{v} km/h vs {drive_kmh:.1f} while driving",
            )
        if value(p.direction) == "stationary":
            stationary = time.time() - t_stop
            break
    print("  [info]  " + ", ".join(seen))
    check(
        "Stationary within ~3 min of parking",
        stationary is not None,
        f"after {stationary:.0f} s" if stationary else "never",
    )
    check("parked: speed 0", kmh(p.speed) == 0, value(p.speed))
    check("parked: ETA unknown", value(p.eta) in UNSET, value(p.eta))
    return lat


def test_aging(p: Pair, lat: float):
    section("AGING: mover quiet for GPS silence + freeze -> its motion counts as 0")
    quiet = 60.0 + 180.0  # options set by main() for this section
    lat, true_kmh = drive(p, lat, _STEP, 13)  # 130 s: the whole window is the drive
    t_quiet = time.time() - p.settle
    check("Bob driving away -> diverging", value(p.direction) == "diverging", value(p.direction))
    s0 = kmh(p.speed)

    time.sleep(max(0.0, t_quiet + 60 - time.time()))
    inject(ALICE, _A_LAT)  # only the parked partner reports
    time.sleep(p.settle)
    s1 = kmh(p.speed)
    check(
        "~60 s quiet: partner's fix keeps Bob's motion (still diverging, same speed)",
        value(p.direction) == "diverging" and s0 and s1 and abs(s1 - s0) <= 0.1 * s0,
        f"{value(p.direction)} {s0} -> {s1} km/h",
    )

    time.sleep(max(0.0, t_quiet + 160 - time.time()))
    inject(ALICE, _A_LAT)
    time.sleep(p.settle)
    check(
        "~160 s quiet (< silence + freeze): partner's fix still keeps Bob's motion",
        value(p.direction) == "diverging",
        f"{value(p.direction)} {value(p.speed)}",
    )

    done = wait_for(
        lambda: value(p.direction) == "stationary", quiet + 120 - (time.time() - t_quiet), 1
    )
    took = time.time() - t_quiet
    check(
        f"Stationary, speed 0 once quiet for silence + freeze ({quiet:.0f} s)",
        done and took >= quiet - p.settle and kmh(p.speed) == 0,
        f"after {took:.0f} s {value(p.direction)} {value(p.speed)}" if done else "never",
    )
    return lat


def test_max_speed_off(p: Pair, lat: float):
    section("MAX-SPEED-0: Max speed 0 is really off (no hidden 1000 km/h cap)")
    max_kmh = float(state(p.entry.settings)["attributes"]["max_speed_kmh"])
    check("pair has Max speed 0", max_kmh == 0, f"{max_kmh} km/h")
    time.sleep(10)
    inject(BOB, lat + _JUMP_DEG)  # ~300 km in ~10 s (~100 000 km/h)
    got = wait_for(lambda: (num(p.distance) or 0) > 250_000, p.settle + 10)
    check("300 km jump in ~10 s accepted", got, value(p.distance))
    return lat + _JUMP_DEG


def test_silence(p: Pair):
    section("SILENCE: no update for silence + freeze -> Stationary; zone time keeps counting")
    silence, hold = 60.0, 180.0
    inject(ALICE, _A_LAT)
    inject(BOB, _A_LAT + 5 * _STEP)  # ~500 m; first fix after the options reload
    time.sleep(10)
    inject(ALICE, _A_LAT)
    inject(BOB, _A_LAT + 4 * _STEP)
    t_last = time.time()
    got = wait_for(lambda: value(p.direction) == "approaching", p.settle + 10)
    check("approaching before the silence", got, value(p.direction))
    z0, t0 = zone_minutes(p.entry), time.time()
    done = wait_for(lambda: value(p.direction) == "stationary", silence + hold + 240, 1)
    z1, t1 = zone_minutes(p.entry), time.time()
    took = t1 - t_last
    check(
        f"Stationary only after silence {silence:.0f} s + freeze {hold:.0f} s",
        done and took >= silence + hold,
        f"after {took:.0f} s" if done else "never",
    )
    check("silence: speed 0", kmh(p.speed) == 0, value(p.speed))
    check("silence: ETA unknown", value(p.eta) in UNSET, value(p.eta))
    counted = (z1 - z0) * 60
    check(
        "today's zone time counted through the freeze (= wall clock +-20 s)",
        abs(counted - (t1 - t0)) <= 20,
        f"zone time +{counted:.0f} s over {t1 - t0:.0f} s",
    )


# ── repo files ────────────────────────────────────────────────────────────────


def _help(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    return {
        s: {k: d[s]["step"]["advanced"]["data_description"].get(k) for k in _HELP_KEYS}
        for s in ("config", "options")
    }


def test_strings():
    section("STRINGS: 4 help texts in every locale, config + options, no English fallback")
    src = _help(_I18N / "strings.json")
    en = src["config"]
    check("strings.json: config == options", src["options"] == en)
    check("strings.json: all 4 present", all(en.values()), str([k for k, v in en.items() if not v]))
    check(
        "strings.json: new texts (0 = off, landing, Stationary, zone times)",
        "0 = off" in en["max_speed_kmh"]
        and "landing" in en["max_speed_kmh"]
        and "Stationary" in en["resync_silence_s"]
        and "zone times keep updating" in en["resync_hold_s"],
    )
    for f in sorted((_I18N / "translations").glob("*.json")):
        loc = _help(f)
        same_sections = loc["options"] == loc["config"]
        present = all(loc["config"].values())
        if f.stem == "en":
            ok, detail = loc["config"] == en and same_sections, "en == strings.json"
        else:
            english = [k for k in _HELP_KEYS if loc["config"][k] == en[k]]
            ok, detail = present and same_sections and not english, f"English: {english}"
        check(f"{f.name}: 4 help texts, config == options", ok, detail)


# ── main ────────────────────────────────────────────────────────────────────────


def main() -> int:
    print("\nEntity Distance smoke — 0.5.2 direction / speed / ETA rules")
    test_strings()
    zone, pair = Pair(Entry(ENTRY_ZONE)), Pair(Entry(ENTRY_PAIR))
    orig_opts = current_options(pair.entry)
    orig = {e: state(e) for e in (ALICE, BOB)}
    base = {**orig_opts, "max_speed_kmh": 0, "resync_silence_s": 600, "resync_hold_s": 60}
    opts_changed = False

    keys = ("resync_silence_s", "resync_hold_s")

    def apply(values):
        set_options(pair.entry, values)
        assert wait_for(
            lambda: all(
                float(state(pair.entry.settings)["attributes"][k]) == float(values[k]) for k in keys
            ),
            30,
        ), "options not applied"

    try:
        test_teleport_and_landing(zone)
        if any(float(base[k]) != float(orig_opts[k]) for k in ("max_speed_kmh", *keys)):
            opts_changed = True
            apply(base)
        test_first_fix_after_restart(pair)
        lat = test_raw_speed_and_repeats(pair)
        lat = test_max_speed_off(pair, lat)
        opts_changed = True
        apply({**base, "resync_silence_s": 60, "resync_hold_s": 180})  # reloads the entry
        test_aging(pair, lat)
        test_silence(pair)
    finally:
        section("Restore")
        try:
            if opts_changed:
                apply(orig_opts)
                print("  options restored")
        finally:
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
