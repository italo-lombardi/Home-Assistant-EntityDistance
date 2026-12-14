"""Approach Speed is timed by fix arrival, not by the debounced calc (0.5.2).

HA's Debouncer runs a fix that lands inside its cooldown up to debounce_s early relative to
one that starts a cooldown: with debounce 5 s and a steady fix every 8 s the calcs ran 5 and
11 s apart, so a real 100 km/h alternated ~158 / ~74 km/h. A batch that also carries the
still partner's fix is timed by the mover's own interval, not the partner's; one where both
move is timed by the longer interval (both moves are in the delta), unless the other side's
move is within its GPS accuracy (parked noise).
"""

from __future__ import annotations

import random
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.entity_distance.const import DOMAIN
from custom_components.entity_distance.coordinator import EntityDistanceCoordinator
from custom_components.entity_distance.models import pair_key

P, Q = "person.mover", "person.home"
_M = 1 / 111_195  # degrees of latitude per metre


def _set(hass, e, north_m, lon=-0.1, acc=10):
    attrs = {"latitude": 51.5 + north_m * _M, "longitude": lon}
    if acc is not None:  # None: a tracker that reports no gps_accuracy
        attrs["gps_accuracy"] = acc
    hass.states.async_set(e, "not_home", attrs)


async def _record(
    hass,
    freezer,
    pos_p,
    pos_q,
    fix_p,
    fix_q,
    debounce_s=5,
    dur=600,
    acc_p=10,
    max_speed=1000,
    acc_q=10,
):
    """Real Debouncer + listener: P and Q (north metres at second t, `pos_q` may also return
    (north, lon)) re-fix at the given seconds. Returns (direction, speed) each second."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "entities": [P, Q],
            "debounce_s": debounce_s,
            "max_accuracy_m": 200,
            "max_speed_kmh": max_speed,
            "resync_silence_s": 0,
            "resync_hold_s": 60,
            "min_updates_reliable": 1,
            "updates_window_s": 1800,
            "require_reliable": False,
        },
    )
    entry.add_to_hass(hass)
    coord = EntityDistanceCoordinator(hass, entry)

    def _q(t):
        q = pos_q(t)
        _set(hass, Q, *(q if isinstance(q, tuple) else (q,)), acc=acc_q)

    _q(0)
    _set(hass, P, pos_p(0), acc=acc_p)
    # The Debouncer's cooldown runs on the loop clock: make it follow the frozen wall clock.
    clock = [hass.loop.time()]
    rec = []
    with (
        patch.object(coord, "_async_load_state", new=AsyncMock()),
        patch.object(coord, "_async_save_state", new=AsyncMock()),
        patch.object(hass.loop, "time", new=lambda: clock[0]),
    ):
        await coord.async_setup()
        for i in range(1, dur):
            if i in fix_p:
                _set(hass, P, pos_p(i), acc=acc_p)
            if i in fix_q:
                _q(i)
            await hass.async_block_till_done()
            freezer.tick(1)
            clock[0] += 1
            await hass.async_block_till_done()
            ps = coord._pair_states[pair_key(P, Q)]
            rec.append((ps.direction, ps.closing_speed_kmh))
        coord.async_unload()
    return rec


def _before_fixes(rec, fixes):
    """Speeds read the second before each of P's fixes (rec[i - 1] is second i)."""
    return [rec[t - 2][1] for t in sorted(fixes) if t >= 2]


async def test_steady_fixes_under_debounce_read_true_speed(hass, freezer):
    fixes = set(range(1, 100, 8))
    rec = await _record(
        hass, freezer, lambda t: 5000 - 100 / 3.6 * t, lambda t: 0.0, fixes, set(), dur=100
    )
    speeds = _before_fixes(rec, fixes)
    assert all(s == pytest.approx(100, rel=0.1) for s in speeds[3:]), speeds


async def test_still_partner_fix_does_not_stretch_walker_interval(hass, freezer):
    # Debounce 30 s, walker fixes every 30 s, the still partner 20 s after each: the
    # partner's fix starts a cooldown the walker's next fix lands in.
    fixes = set(range(1, 360, 30))
    rec = await _record(
        hass,
        freezer,
        lambda t: 5000 - 5 / 3.6 * t,
        lambda t: (0.0, -0.1 + (t // 30 % 2) * 1e-5),  # ~0.7 m east-west
        fixes,
        set(range(21, 360, 30)),
        debounce_s=30,
        dur=360,
    )
    got = [s for s in _before_fixes(rec, fixes)[4:] if s]
    assert len(got) >= 6, rec
    assert all(s == pytest.approx(5, rel=0.1) for s in got), got


async def test_two_movers_timed_by_longer_interval(hass, freezer):
    # 90 km/h fixing every 6 s closing on 50 km/h fixing every 10 s (true 140 km/h): timing
    # a batch by the chatty side's 6 s (the per-side timing's biggest mover) read up to
    # 173 km/h, over a 150 km/h max speed.
    rec = await _record(
        hass,
        freezer,
        lambda t: 30000 - 90 / 3.6 * t,
        lambda t: 50 / 3.6 * t,
        set(range(1, 600, 6)),
        set(range(3, 600, 10)),
    )
    got = [s for d, s in rec[90:] if d == "approaching" and s]
    assert got, rec
    assert max(got) <= 150, max(got)


async def test_parked_partner_noise_does_not_stretch_walker_interval(hass, freezer):
    # Walker every 5 s (7 m) vs a parked partner every 60 s with up to ±4 m GPS noise
    # (acc 10 m), debounce 5: a noise fix batched with the walker's must not time the batch
    # by the partner's 60 s (read stationary ~40% of the time before 0.5.2).
    rng = random.Random(460)
    noise = [rng.uniform(-4, 4) for _ in range(900)]
    rec = await _record(
        hass,
        freezer,
        lambda t: 3000 - 1.4 * t,
        lambda t: noise[t],
        set(range(1, 900, 5)),
        set(range(13, 900, 60)),
        dur=900,
    )
    dirs = [d for d, _ in rec[90:]]
    assert dirs.count("approaching") / len(dirs) > 0.97, dirs


async def test_unequal_two_movers_not_over_read(hass, freezer):
    # 50 km/h fixing every 10 s closing on a 4 km/h walker fixing every 60 s (true 54):
    # dividing the walker's 67 m by the car's 10 s read 74 km/h. Each side's share is
    # divided by its own interval.
    rec = await _record(
        hass,
        freezer,
        lambda t: 10000 - 50 / 3.6 * t,
        lambda t: 4 / 3.6 * t,
        set(range(1, 700, 10)),
        set(range(3, 700, 60)),
        dur=700,
    )
    got = [s for d, s in rec[60:] if d == "approaching" and s]
    assert got, rec
    assert max(got) <= 54 * 1.05, max(got)


async def test_two_movers_do_not_trip_max_speed(hass, freezer):
    # 90 + 50 km/h (true 140) with a 150 km/h max speed: no batch reads over it, so
    # Direction never drops to unknown from a false teleport reject.
    rec = await _record(
        hass,
        freezer,
        lambda t: 30000 - 90 / 3.6 * t,
        lambda t: 50 / 3.6 * t,
        set(range(1, 600, 6)),
        set(range(3, 600, 10)),
        max_speed=150,
    )
    assert all(d == "approaching" for d, _ in rec[60:]), rec


@pytest.mark.parametrize(("debounce_s", "acc_q"), [(0, 10), (30, None)])
async def test_still_partner_in_movers_batch_does_not_end_walk(hass, freezer, debounce_s, acc_q):
    # Walker (acc 20) every 90 s at 4 km/h, still partner every 40 s: when both fix in
    # one batch the partner was marked a mover, so its next fix alone skipped the
    # still-partner hold and committed stationary (~30% of the walk). A partner reporting
    # no gps_accuracy is judged against the 15 m floor, not 0 (14% with debounce 30).
    rec = await _record(
        hass,
        freezer,
        lambda t: 5000 - 4 / 3.6 * t,
        lambda t: (t % 7) * 0.3,
        set(range(1, 2400, 90)),
        set(range(1, 2400, 40)),
        debounce_s=debounce_s,
        dur=2400,
        acc_p=20,
        acc_q=acc_q,
    )
    dirs = [d for d, _ in rec[400:]]
    assert "stationary" not in dirs, dirs.count("stationary")


async def test_rate_against_distance_change_leaves_speed_unknown(hass, freezer):
    # Walker approaches 6 km/h with a fix every 120 s; the partner drives away 36 km/h with
    # a fix every 5 s: they separate at 30 km/h. On a walker fix the distance change holds
    # its whole 120 s approach but only 5 s of the drive: "approaching", while the rate says
    # separating. It read "approaching 30 km/h, ETA 122 min".
    rec = await _record(
        hass,
        freezer,
        lambda t: 5000 - 6 / 3.6 * t,
        lambda t: -36 / 3.6 * t,
        set(range(1, 600, 120)),
        set(range(3, 600, 5)),
    )
    bad = [(i, d, s) for i, (d, s) in enumerate(rec) if i >= 130 and d == "approaching" and s]
    assert not bad, bad
    assert any(d == "diverging" and s >= 25 for d, s in rec[130:])


async def test_fast_tracker_step_not_divided_by_floor(hass, freezer):
    # A 1-2 s tracker's step waits for its interval to reach 5 s: dividing a 2 s step by the
    # 5 s floor read an approach at 50 km/h (100 toward, partner 50 away) as diverging 10.
    rec = await _record(
        hass,
        freezer,
        lambda t: 20000 - 100 / 3.6 * t,
        lambda t: -50 / 3.6 * t,
        set(range(1, 400, 2)),
        set(range(3, 400, 10)),
        debounce_s=0,
    )
    tail = rec[60:]
    assert all(d == "approaching" for d, _ in tail), sorted({d for d, _ in tail})
    assert min(s for _, s in tail) >= 45, min(s for _, s in tail)


async def test_chatty_parked_partner_noise_does_not_swing_walker_speed(hass, freezer):
    # Walker 3 km/h with a fix every 200 s; the parked partner reports every 2 s with +-10 m
    # noise (acc 20). Its jitter over 2 s got its own rate: the walker read 0.05-7 km/h.
    rng = random.Random(4)
    noise = [rng.uniform(-10, 10) for _ in range(1400)]
    rec = await _record(
        hass,
        freezer,
        lambda t: 5000 - 3 / 3.6 * t,
        lambda t: noise[t],
        set(range(1, 1300, 200)),
        set(range(2, 1300, 2)),
        dur=1300,
        acc_q=20,
    )
    speeds = [s for d, s in rec if d == "approaching" and s is not None]
    assert speeds, sorted({d for d, _ in rec})
    assert all(2.4 <= s <= 3.6 for s in speeds), (min(speeds), max(speeds))
