"""Displayed closing speed is measured over each pending device's own silence.

Sequences are the real production fix histories behind two observed speed spikes
(331.7 and 547.8 km/h for real ~26 km/h moves).
"""

from datetime import datetime, timedelta
from unittest.mock import patch

from custom_components.entity_distance.models import pair_key
from tests.conftest import make_state, make_zone_state
from tests.test_zone_fallback_and_speed_filter import _make_coord_coordinator

A, B = "person.a", "person.b"


def _replay(events):
    """events: (HH:MM:SS.ff, 'a'|'b'|'tick', distance_m, accuracy). Returns last result."""
    coord = _make_coord_coordinator(entities=[A, B], max_speed_kmh=1000.0)
    ps = coord._pair_states[pair_key(A, B)]
    result = None
    for t, who, dist, acc in events:
        now = datetime.fromisoformat(f"2026-12-09T{t}+00:00")
        sa, sb = make_state(A, 51.5, -0.1, accuracy=acc), make_state(B, 51.5, -0.1, accuracy=acc)
        coord.hass.states.get.side_effect = lambda e, sa=sa, sb=sb: {A: sa, B: sb}[e]
        coord.hass.states.async_all.return_value = []
        pending = set()
        if who == "a":
            pending = {A}
            ps.prev_update_a, ps.last_update_a = ps.last_update_a, now
        elif who == "b":
            pending = {B}
            ps.prev_update_b, ps.last_update_b = ps.last_update_b, now
        with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=dist):
            result = coord._calc_pair(ps, A, B, now, pending)
    return result


def test_silent_device_fix_after_other_devices_zero_delta_fix():
    """Phone b silent 188 s while phone a reports a ~0 delta fix 14 s before b's fix:
    1444 m / 188 s ~ 26 km/h, not 1444 m / 14.5 s = 332 km/h."""
    result = _replay(
        [
            ("11:19:53.57", "b", 3736.356, 12),
            ("11:20:45.31", "b", 4244.454, 12),
            ("11:21:12.26", "b", 4461.046, 12),
            ("11:24:06.29", "a", 4461.572, 12),
            ("11:24:20.84", "b", 5905.875, 12),
        ]
    )
    assert result.direction == "diverging"
    assert 20 < result.closing_speed_kmh < 30


def test_single_device_stream_speed_unchanged():
    result = _replay(
        [
            ("11:19:53.57", "b", 3736.356, 12),
            ("11:20:45.31", "b", 4244.454, 12),
            ("11:21:12.26", "b", 4461.046, 12),
            ("11:24:06.29", "tick", 4461.572, 12),
            ("11:24:20.84", "b", 5905.875, 12),
        ]
    )
    assert 20 < result.closing_speed_kmh < 30


def test_first_fix_per_device_after_restart_publishes_no_speed():
    """After a restart the other phone's first fix seeded the baseline; this phone's
    first fix must not become 1.5 km / 9 s = 566 km/h. Direction stays, speed/ETA unknown."""
    result = _replay(
        [
            ("19:26:50.00", "tick", 38.36, 10),
            ("19:27:11.95", "a", 38.36, 10),
            ("19:27:21.23", "b", 1537.612, 10),
        ]
    )
    assert result.direction == "diverging"
    assert result.closing_speed_kmh is None
    assert result.eta_minutes is None
    # the baseline was seeded: the next fix of the same device is measured normally
    result = _replay(
        [
            ("19:26:50.00", "tick", 38.36, 10),
            ("19:27:11.95", "a", 38.36, 10),
            ("19:27:21.23", "b", 1537.612, 10),
            ("19:28:21.23", "b", 1600.0, 10),
        ]
    )
    assert result.closing_speed_kmh is not None


def test_single_device_stream_with_debounce_not_biased():
    """Debounce 3 s: fixes arrive every 30 s, are calculated 3 s later. delta_s must stay
    30 s (not 33): 250 m / 30 s = 30 km/h, closing speed must not read ~27."""
    coord = _make_coord_coordinator(entities=[A, B], max_speed_kmh=1000.0)
    coord._debounce_s = 3.0
    ps = coord._pair_states[pair_key(A, B)]
    result = None
    for i, dist in enumerate([1000.0, 1250.0, 1500.0]):
        arrival = datetime.fromisoformat("2026-12-09T12:00:00+00:00") + timedelta(seconds=30 * i)
        now = arrival + timedelta(seconds=3)
        sa, sb = make_state(A, 51.5, -0.1, accuracy=0), make_state(B, 51.5, -0.1, accuracy=0)
        coord.hass.states.get.side_effect = lambda e, sa=sa, sb=sb: {A: sa, B: sb}[e]
        coord.hass.states.async_all.return_value = []
        ps.prev_update_b, ps.last_update_b = ps.last_update_b, arrival
        with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=dist):
            result = coord._calc_pair(ps, A, B, now, {B})
    assert 29.5 < result.closing_speed_kmh < 30.5


Z = "zone.work"


def _zone_pair_coord():
    coord = _make_coord_coordinator(entities=[A, Z], max_speed_kmh=1000.0)
    coord.hass.states.async_all.return_value = []
    zone = make_zone_state(Z, 51.5, -0.1)
    person = make_state(A, 51.5, -0.1, accuracy=0)
    coord.hass.states.get.side_effect = lambda e: {A: person, Z: zone}[e]
    return coord, coord._pair_states[pair_key(A, Z)]


def test_zone_side_previous_update_does_not_stretch_speed_interval():
    """Person arrives at the zone: person fix + zone occupancy change in one batch. The zone's
    previous update is hours old; it must not become the speed interval (would give ~0 km/h
    and disable the teleport gate)."""
    coord, ps = _zone_pair_coord()
    t0 = datetime.fromisoformat("2026-12-09T12:00:00+00:00")
    # seed: person fix at t0
    ps.prev_update_a, ps.last_update_a = None, t0
    with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=1000.0):
        coord._calc_pair(ps, A, Z, t0, {A})
    # 30 s later: person moved 250 m closer; zone changed too, its previous change 6 h ago
    t1 = t0 + timedelta(seconds=30)
    ps.prev_update_a, ps.last_update_a = t0, t1
    ps.prev_update_b, ps.last_update_b = t0 - timedelta(hours=6), t1
    with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=750.0):
        result = coord._calc_pair(ps, A, Z, t1, {A, Z})
    assert 29.5 < result.closing_speed_kmh < 30.5


def test_first_person_fix_after_restart_vs_zone_still_publishes_speed():
    """The zone's last_update is not a GPS baseline seed: a person's first fix after a
    restart must not be treated as 'other device already seeded'."""
    coord, ps = _zone_pair_coord()
    t0 = datetime.fromisoformat("2026-12-09T12:00:00+00:00")
    ps.last_update_b = t0 - timedelta(seconds=100)  # zone changed once since restart
    ps.prev_update_a, ps.last_update_a = None, t0
    with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=1000.0):
        coord._calc_pair(ps, A, Z, t0, {A})
    t1 = t0 + timedelta(seconds=30)
    ps.prev_update_a, ps.last_update_a = None, t1  # prev unknown (transient)
    with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=750.0):
        result = coord._calc_pair(ps, A, Z, t1, {A})
    assert result.closing_speed_kmh is not None
