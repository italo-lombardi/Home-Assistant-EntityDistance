"""Approach Speed comes from each device's own fixes, stamped at arrival.

Sequences are the real production fix histories behind two observed speed spikes
(331.7 and 547.8 km/h for real ~26 km/h moves).
"""

from datetime import datetime, timedelta

import pytest

from custom_components.entity_distance.models import pair_key
from tests.test_zone_nonfix_writes import _arrive, _coord, _person, _recalc, _zone

A, B, Z = "person.a", "person.b", "zone.home"
K = pair_key(A, B)
M_PER_DEG_LAT = 111_250.0  # near 51.5 N


def _at(hms):
    return datetime.fromisoformat(f"2026-12-09T{hms}+00:00")


def _north(entity, dist_m, acc=12):
    """A position dist_m north of person.a (which stays at 51.5)."""
    return _person(entity, 51.5 + dist_m / M_PER_DEG_LAT, acc=acc)


async def _replay(events):
    """events: (HH:MM:SS.ff, 'a'|'b'|'tick', distance_m). A stays put; B moves."""
    coord = _coord([A, B], resync_silence_s=0.0, max_speed_kmh=1000.0)
    ps = None
    for t, who, dist in events:
        now = _at(t)
        if who == "a":
            _arrive(coord, _person(A, 51.5, acc=12), now)
        elif who == "b":
            _arrive(coord, _north(B, dist), now)
        ps = (await _recalc(coord, now))[K]
    return ps


_PROD = [
    ("11:19:50.00", "a", 0),
    ("11:19:53.57", "b", 3736.356),
    ("11:20:45.31", "b", 4244.454),
    ("11:21:12.26", "b", 4461.046),
    ("11:24:06.29", "a", 0),
    ("11:24:20.84", "b", 5905.875),
]


async def test_silent_device_fix_after_other_devices_fix():
    """Phone b silent 188 s while phone a reports a ~0 move 14 s before b's fix:
    1444 m / 188 s ~ 27.6 km/h, not 1444 m / 14.5 s = 358 km/h."""
    ps = await _replay(_PROD)
    assert ps.direction == "diverging"
    assert 26 < ps.closing_speed_kmh < 29


async def test_timer_tick_does_not_change_the_rate():
    events = [e if e[0] != "11:24:06.29" else ("11:24:06.29", "tick", 0) for e in _PROD]
    ps = await _replay(events)
    assert 26 < ps.closing_speed_kmh < 29


async def test_first_fix_per_device_after_restart_has_no_speed():
    """After a restart each device's first fix has nothing to compare with: direction
    stays, Approach Speed and ETA are unknown. Its next fix is measured normally."""
    events = [
        ("19:27:11.95", "a", 0),
        ("19:27:21.23", "b", 1537.612),
    ]
    ps = await _replay(events)
    assert ps.direction is None
    assert ps.closing_speed_kmh is None
    assert ps.eta_minutes is None
    ps = await _replay([*events, ("19:28:21.23", "b", 1600.0)])
    assert ps.direction == "diverging"
    assert ps.closing_speed_kmh == pytest.approx(62.4 / 60 * 3.6, rel=0.05)


@pytest.mark.parametrize("debounce_s", [0, 3, 30, 60])
async def test_debounce_does_not_bias_speed(debounce_s):
    """Fixes every 30 s, each calculated debounce_s later: 250 m / 30 s = 30 km/h."""
    coord = _coord([A, B], resync_silence_s=0.0, max_speed_kmh=1000.0)
    t0 = _at("12:00:00")
    _arrive(coord, _person(A, 51.5, acc=0), t0)
    ps = None
    for i, dist in enumerate([1000.0, 1250.0, 1500.0]):
        arrival = t0 + timedelta(seconds=30 * i)
        _arrive(coord, _north(B, dist, acc=0), arrival)
        ps = (await _recalc(coord, arrival + timedelta(seconds=debounce_s)))[K]
    assert [f[0] for f in coord._fixes[B]] == [t0 + timedelta(seconds=30 * i) for i in range(3)]
    assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)


async def test_zone_change_in_same_batch_does_not_stretch_speed():
    """Person arrives at the zone: person fix + zone occupancy change in one batch. The
    zone's previous update is hours old; the person's own fixes give the rate."""
    coord = _coord([A, Z], resync_silence_s=0.0, max_speed_kmh=1000.0)
    kz = pair_key(A, Z)
    t0 = _at("12:00:00")
    _arrive(coord, _zone(lat=51.5, state="0"), t0 - timedelta(hours=6))
    _arrive(coord, _person(A, 51.5 + 1000 / M_PER_DEG_LAT, acc=0), t0)
    await _recalc(coord, t0)
    t1 = t0 + timedelta(seconds=30)
    _arrive(coord, _person(A, 51.5 + 750 / M_PER_DEG_LAT, acc=0), t1)
    _arrive(coord, _zone(lat=51.5, state="1"), t1)
    ps = (await _recalc(coord, t1))[kz]
    assert ps.direction == "approaching"
    assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)


async def test_first_person_fix_after_restart_vs_zone_has_no_speed():
    """A zone is never a seed: the person's first fix after a restart has no speed."""
    coord = _coord([A, Z], resync_silence_s=0.0, max_speed_kmh=1000.0)
    kz = pair_key(A, Z)
    t0 = _at("12:00:00")
    _arrive(coord, _zone(lat=51.5, state="0"), t0 - timedelta(seconds=100))
    coord._pair_states[kz].direction = "approaching"  # restored from storage
    coord._pair_states[kz].closing_speed_kmh = 40.0
    _arrive(coord, _person(A, 51.5 + 1000 / M_PER_DEG_LAT, acc=0), t0)
    ps = (await _recalc(coord, t0))[kz]
    assert ps.direction == "approaching"
    assert ps.closing_speed_kmh is None
    assert ps.eta_minutes is None
    t1 = t0 + timedelta(seconds=30)
    _arrive(coord, _person(A, 51.5 + 750 / M_PER_DEG_LAT, acc=0), t1)
    ps = (await _recalc(coord, t1))[kz]
    assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)
