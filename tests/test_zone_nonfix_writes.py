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
# Zone writes: the zone is a fixed point, the person's own fixes give the rate
# ---------------------------------------------------------------------------

KZ = pair_key(P, Z)
# Person fixes 1.112 km apart, 60 s apart: 66.7 km/h.
_SPEED = 1112.0 / 60 * 3.6


async def _person_vs_home(zone_write):
    """Person fixes at +0, +60, +120 s moving toward home; a zone write at +90 s."""
    coord = _coord([P, Z], resync_silence_s=0.0)
    t0 = _t("12:00:00")
    _arrive(coord, _zone(trackers=["device_tracker.x"]), t0 - timedelta(hours=6))
    await _recalc(coord, t0 - timedelta(hours=6))  # no person state yet: invalid
    _arrive(coord, _person(P, 51.60), t0)
    await _recalc(coord, t0)
    _arrive(coord, _person(P, 51.59), t0 + timedelta(seconds=60))
    ps = (await _recalc(coord, t0 + timedelta(seconds=60)))[KZ]
    assert ps.direction == "approaching"
    assert ps.closing_speed_kmh == pytest.approx(_SPEED, rel=0.01)
    before = (ps.direction, ps.closing_speed_kmh, ps.eta_minutes)
    _arrive(coord, zone_write, t0 + timedelta(seconds=90))
    ps = (await _recalc(coord, t0 + timedelta(seconds=90)))[KZ]
    during = (ps.direction, ps.closing_speed_kmh, ps.eta_minutes)
    _arrive(coord, _person(P, 51.58), t0 + timedelta(seconds=120))
    ps = (await _recalc(coord, t0 + timedelta(seconds=120)))[KZ]
    return before, during, ps, coord


class TestZoneNonFixWrites:
    async def test_zone_attribute_only_write_is_not_a_fix(self):
        # zone.home rewrites its device_trackers list: same state, same lat/lon.
        write = _zone(trackers=["device_tracker.x", "device_tracker.y"])
        before, during, ps, coord = await _person_vs_home(write)
        assert during == pytest.approx(before)
        assert Z not in coord._fixes
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(_SPEED, rel=0.01)
        assert ps.eta_minutes == pytest.approx(ps.distance_m / (_SPEED / 3.6) / 60, rel=0.01)

    async def test_zone_occupancy_change_is_not_a_fix(self):
        before, during, ps, _ = await _person_vs_home(
            _zone(state="1", trackers=["device_tracker.x"])
        )
        assert during == pytest.approx(before)
        assert ps.closing_speed_kmh == pytest.approx(_SPEED, rel=0.01)

    async def test_edited_zone_moves_distance_not_speed(self):
        coord = _coord([P, Z], resync_silence_s=600.0)
        t0 = _t("12:00:00")
        _arrive(coord, _zone(), t0 - timedelta(hours=6))
        _arrive(coord, _person(P, 51.60), t0)
        await _recalc(coord, t0)
        _arrive(coord, _person(P, 51.59), t0 + timedelta(seconds=60))
        d_before = (await _recalc(coord, t0 + timedelta(seconds=60)))[KZ].distance_m
        t2 = t0 + timedelta(seconds=90)
        _arrive(coord, _zone(lat=51.55), t2)  # zone moved: coordinates changed
        ps = (await _recalc(coord, t2))[KZ]
        assert ps.distance_m < d_before - 5000
        # The rate is the person's own fixes measured to the zone's new centre.
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(_SPEED, rel=0.01)

    @pytest.mark.parametrize("scanner_first", [True, False])
    async def test_scanner_keepalive_is_not_a_fix(self, scanner_first):
        # Scanner person (no GPS, state "home" -> zone.home centre) vs a GPS person.
        coord = _coord([P, Q], resync_silence_s=0.0)
        k = pair_key(P, Q)
        scanner, gps = (P, Q) if scanner_first else (Q, P)
        coord.states[Z] = _zone()
        t0 = _t("12:00:00")
        _arrive(coord, State(scanner, "home", {}), t0)
        _arrive(coord, _person(gps, 51.60), t0)
        await _recalc(coord, t0)
        _arrive(coord, _person(gps, 51.59), t0 + timedelta(seconds=60))
        ps = (await _recalc(coord, t0 + timedelta(seconds=60)))[k]
        assert ps.direction == "approaching"
        speed = ps.closing_speed_kmh
        # Scanner keepalive: fixed point, adds nothing, the GPS rate stays.
        _arrive(coord, State(scanner, "home", {"battery": 50}), t0 + timedelta(seconds=90))
        ps = (await _recalc(coord, t0 + timedelta(seconds=90)))[k]
        assert coord._fixes[scanner] == []
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(speed)
        assert speed == pytest.approx(_SPEED, rel=0.01)
