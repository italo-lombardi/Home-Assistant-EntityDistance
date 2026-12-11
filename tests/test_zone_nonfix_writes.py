"""Zone writes that don't move the zone are not position fixes.

Prod 2026-12-11: zone.home occupancy changes and attribute-only writes (device_trackers list
rewrite, same lat/lon) re-ran direction (false stationary) and re-stamped the speed baseline of
every person/car vs home pair (bogus 7.6 km/h on the next real fix).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import State
import pytest

from custom_components.entity_distance.models import pair_key
from tests.test_zone_fallback_and_speed_filter import _make_coord_coordinator

P, Q, Z = "person.a", "person.b", "zone.home"
_CO = "custom_components.entity_distance.coordinator"


def _t(hms, day="2026-12-11"):
    return datetime.fromisoformat(f"{day}T{hms}+00:00")


def _coord(entities, resync_silence_s=600.0, max_speed_kmh=150.0):
    coord = _make_coord_coordinator(
        entities=entities, max_speed_kmh=max_speed_kmh, resync_silence_s=resync_silence_s
    )
    coord._debouncer = MagicMock()
    coord._pending_updates = set()
    coord._pending_fixes = set()
    coord._entity_to_pairs = {}
    for k in coord._pair_states:
        for e in k:
            coord._entity_to_pairs.setdefault(e, []).append(k)
    coord._unloaded = False
    coord.hass.is_stopping = False
    coord.hass.async_create_task = MagicMock()
    coord.states = {}
    coord.hass.states.get.side_effect = coord.states.get
    coord.hass.states.async_all.side_effect = lambda domain=None: [
        s for s in coord.states.values() if domain is None or s.entity_id.startswith(f"{domain}.")
    ]
    coord.async_set_updated_data = MagicMock()
    coord._async_save_state = AsyncMock()
    return coord


def _arrive(coord, new, at):
    """Real _async_state_changed path; updates the state machine."""
    ev = MagicMock()
    ev.data = {
        "entity_id": new.entity_id,
        "old_state": coord.states.get(new.entity_id),
        "new_state": new,
    }
    coord.states[new.entity_id] = new
    with patch(f"{_CO}.dt_util.now", return_value=at):
        coord._async_state_changed(ev)


async def _recalc(coord, at, dist=None):
    """Real async_recalculate; `dist` patches ha_distance (None: real geodesic distance)."""
    with patch(f"{_CO}.dt_util.now", return_value=at):
        if dist is None:
            await coord.async_recalculate()
        else:
            with patch(f"{_CO}.ha_distance", return_value=dist):
                await coord.async_recalculate()
    return coord._pair_states


def _person(e, lat, acc=10, state="not_home"):
    return State(e, state, {"latitude": lat, "longitude": -0.1, "gps_accuracy": acc})


def _zone(lat=51.5, state="0", trackers=()):
    return State(
        Z,
        state,
        {"latitude": lat, "longitude": -0.1, "radius": 100, "device_trackers": list(trackers)},
    )


# ---------------------------------------------------------------------------
# Fix 1: zone.* writes that are not position fixes
# ---------------------------------------------------------------------------

KZ = pair_key(P, Z)


async def _person_vs_home(zone_write):
    """Person fixes at +0 (1000 m), +60 (700 m); zone write at +90; person fix at +120 (400 m)."""
    coord = _coord([P, Z], resync_silence_s=0.0)
    t0 = _t("12:00:00")
    _arrive(coord, _zone(trackers=["device_tracker.x"]), t0 - timedelta(hours=6))
    await _recalc(coord, t0 - timedelta(hours=6), 1000.0)  # no person state yet: invalid
    _arrive(coord, _person(P, 51.60), t0)
    await _recalc(coord, t0, 1000.0)
    _arrive(coord, _person(P, 51.59), t0 + timedelta(seconds=60))
    ps = (await _recalc(coord, t0 + timedelta(seconds=60), 700.0))[KZ]
    assert ps.direction == "approaching"
    assert ps.closing_speed_kmh == pytest.approx(16.8)  # (300 - 20) m / 60 s
    before = (ps.direction, ps.closing_speed_kmh, ps.eta_minutes, ps.last_fix_time)
    _arrive(coord, zone_write, t0 + timedelta(seconds=90))
    ps = (await _recalc(coord, t0 + timedelta(seconds=90), 700.0))[KZ]
    during = (ps.direction, ps.closing_speed_kmh, ps.eta_minutes, ps.last_fix_time)
    _arrive(coord, _person(P, 51.58), t0 + timedelta(seconds=120))
    ps = (await _recalc(coord, t0 + timedelta(seconds=120), 400.0))[KZ]
    return before, during, ps, t0


class TestZoneNonFixWrites:
    async def test_zone_attribute_only_write_is_not_a_fix(self):
        # zone.home rewrites its device_trackers list: same state, same lat/lon.
        write = _zone(trackers=["device_tracker.x", "device_tracker.y"])
        before, during, ps, t0 = await _person_vs_home(write)
        assert during == before  # direction/speed/ETA held, baseline not re-stamped
        assert during[3] == t0 + timedelta(seconds=60)
        # next person fix measured over the true person interval (60 s, not 30 s)
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(16.8)
        assert ps.eta_minutes == pytest.approx(400 / (16.8 / 3.6) / 60)
        assert ps.last_fix_time == t0 + timedelta(seconds=120)

    async def test_zone_occupancy_change_is_not_a_fix(self):
        before, during, ps, _ = await _person_vs_home(
            _zone(state="1", trackers=["device_tracker.x"])
        )
        assert during == before
        assert ps.closing_speed_kmh == pytest.approx(16.8)

    def test_zone_occupancy_change_not_in_fixes_does_not_rerun_direction(self):
        # The intended rule at _calc_pair level: a pending zone side outside `fixes` is no fix.
        coord = _coord([P, Z], resync_silence_s=0.0)
        ps = coord._pair_states[KZ]
        coord.states[Z] = _zone(state="1")
        coord.states[P] = _person(P, 51.6)
        t0 = _t("12:00:00")
        ps.last_fix_distance_m, ps.last_fix_time = 1000.0, t0
        ps.direction, ps.closing_speed_kmh = "approaching", 20.0
        ps.last_fix_fallback = (False, False)
        with patch(f"{_CO}.ha_distance", return_value=1000.0):
            coord._calc_pair(ps, P, Z, t0 + timedelta(seconds=30), {Z}, set())
        assert (ps.direction, ps.closing_speed_kmh) == ("approaching", 20.0)
        assert ps.last_fix_time == t0

    async def test_edited_zone_still_counts_as_a_fix(self):
        coord = _coord([P, Z], resync_silence_s=600.0)
        t0 = _t("12:00:00")
        _arrive(coord, _zone(), t0 - timedelta(hours=6))
        _arrive(coord, _person(P, 51.60), t0)
        await _recalc(coord, t0, 1000.0)
        _arrive(coord, _person(P, 51.59), t0 + timedelta(seconds=60))
        await _recalc(coord, t0 + timedelta(seconds=60), 1000.0)
        t2 = t0 + timedelta(seconds=120)
        _arrive(coord, _zone(lat=51.55), t2)  # zone moved: coordinates changed
        assert coord._pending_fixes == {Z}
        ps = (await _recalc(coord, t2, 500.0))[KZ]
        # zone's prev_update is 6 h old: no silent-return, and it is not the speed interval
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx((500 - 20) / 60 * 3.6)
        assert ps.last_fix_time == t2
        assert ps.last_fix_distance_m == 500.0

    @pytest.mark.parametrize("fallback_side", ["a", "b"])
    def test_single_zone_fallback_side_keepalive_is_not_a_fix(self, fallback_side):
        # Scanner person (no GPS, state "home" -> zone.home centre) vs a GPS person.
        coord = _coord([P, Q], resync_silence_s=0.0)
        k = pair_key(P, Q)
        ps = coord._pair_states[k]
        scanner, gps = (P, Q) if fallback_side == "a" else (Q, P)
        coord.states[Z] = _zone()
        coord.states[scanner] = State(scanner, "home", {})
        coord.states[gps] = _person(gps, 51.6)
        t0 = _t("12:00:00")
        ps.last_fix_fallback = (fallback_side == "a", fallback_side == "b")
        ps.last_fix_distance_m, ps.last_fix_time = 1000.0, t0
        ps.direction = "approaching"
        with patch(f"{_CO}.ha_distance", return_value=1000.0):
            coord._calc_pair(ps, P, Q, t0 + timedelta(seconds=30), {scanner}, {scanner})
        assert ps.direction == "approaching"
        assert ps.last_fix_time == t0
        with patch(f"{_CO}.ha_distance", return_value=700.0):
            coord._calc_pair(ps, P, Q, t0 + timedelta(seconds=60), {gps}, {gps})
        assert ps.direction == "approaching"
        assert ps.last_fix_time == t0 + timedelta(seconds=60)
        assert ps.closing_speed_kmh == pytest.approx((300 - 20) / 60 * 3.6)
