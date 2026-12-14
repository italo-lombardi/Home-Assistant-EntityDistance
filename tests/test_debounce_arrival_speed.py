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


def _set(hass, e, north_m, lon=-0.1):
    hass.states.async_set(
        e, "not_home", {"latitude": 51.5 + north_m * _M, "longitude": lon, "gps_accuracy": 10}
    )


async def _record(hass, freezer, pos_p, pos_q, fix_p, fix_q, debounce_s=5, dur=600):
    """Real Debouncer + listener: P and Q (north metres at second t, `pos_q` may also return
    (north, lon)) re-fix at the given seconds. Returns (direction, speed) each second."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            "entities": [P, Q],
            "debounce_s": debounce_s,
            "max_accuracy_m": 200,
            "max_speed_kmh": 1000,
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
        _set(hass, Q, *(q if isinstance(q, tuple) else (q,)))

    _q(0)
    _set(hass, P, pos_p(0))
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
                _set(hass, P, pos_p(i))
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
