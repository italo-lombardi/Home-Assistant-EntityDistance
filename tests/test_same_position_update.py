"""An update repeating EXACTLY the previous coordinates must not restart the speed clock.

Prod 2026-12-10: a cloud tracker re-reported its stale location (same coordinates, Last Update
ticking); when its real new position finally arrived the whole displacement was divided by the
short time since the re-send (233 km/h for a real ~14 km/h move). The same-position update still
counts as an update (Last Update, Update Count) but is not a position fix.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import State
import pytest

from custom_components.entity_distance.coordinator import _same_position
from custom_components.entity_distance.models import pair_key
from tests.conftest import make_state
from tests.test_zone_fallback_and_speed_filter import _make_coord_coordinator

A, B = "person.a", "person.b"
K = pair_key(A, B)


def _t(hms):
    return datetime.fromisoformat(f"2026-12-09T{hms}+00:00")


def _coord(max_speed_kmh):
    coord = _make_coord_coordinator(entities=[A, B], max_speed_kmh=max_speed_kmh)
    coord._debouncer = MagicMock()
    coord._pending_updates = set()
    coord._pending_fixes = set()
    coord._entity_to_pairs = {A: [K], B: [K]}
    coord._unloaded = False
    coord.hass.is_stopping = False
    coord.hass.async_create_task = MagicMock()
    coord.hass.states.async_all.return_value = []
    coord.async_set_updated_data = MagicMock()
    coord._async_save_state = AsyncMock()
    return coord


def _arrive(coord, who, at, old, new):
    """Real _async_state_changed path; `who` is 'a' or 'b'."""
    entity = A if who == "a" else B
    ev = MagicMock()
    ev.data = {"entity_id": entity, "old_state": old, "new_state": new}
    with patch("custom_components.entity_distance.coordinator.dt_util.now", return_value=at):
        coord._async_state_changed(ev)


async def _recalc(coord, at, dist, new_b=None):
    sa = make_state(A, 51.5, -0.1, accuracy=10)
    sb = new_b or make_state(B, 51.5, -0.1, accuracy=10)
    coord.hass.states.get.side_effect = lambda e: {A: sa, B: sb}[e]
    with (
        patch("custom_components.entity_distance.coordinator.dt_util.now", return_value=at),
        patch("custom_components.entity_distance.coordinator.ha_distance", return_value=dist),
    ):
        await coord.async_recalculate()
    return coord._pair_states[K]


def _pos(lat, acc=10, state="home"):
    return State(B, state, {"latitude": lat, "longitude": -0.1, "gps_accuracy": acc})


async def _kia(max_speed_kmh, with_rereport, rereport_kind="same"):
    coord = _coord(max_speed_kmh)
    p0, p1 = _pos(51.6), _pos(51.7)
    _arrive(coord, "b", _t("09:06:00"), None, p0)
    await _recalc(coord, _t("09:06:00"), 700.0, p0)
    if with_rereport:
        # same coordinates (only an attribute differs) = the cloud re-sends the stale location
        again = _pos(51.6, acc=11) if rereport_kind == "same" else _pos(51.60001, acc=11)
        _arrive(coord, "b", _t("09:39:27"), p0, again)
        await _recalc(coord, _t("09:39:27"), 704.0, again)
        p0 = again
    _arrive(coord, "b", _t("09:41:33"), p0, p1)
    return await _recalc(coord, _t("09:41:33"), 8900.0, p1)


class TestKiaSequence:
    async def test_same_position_rereport_does_not_inflate_speed(self):
        ps = await _kia(150.0, with_rereport=True)
        assert 10 < ps.closing_speed_kmh < 20
        assert ps.direction == "diverging"
        assert ps.last_error is None

    async def test_filter_outcome_matches_run_without_rereport(self):
        with_re = await _kia(150.0, with_rereport=True)
        without = await _kia(150.0, with_rereport=False)
        assert without.last_error is None
        assert (with_re.last_error, with_re.data_valid) == (without.last_error, without.data_valid)
        assert with_re.closing_speed_kmh == pytest.approx(without.closing_speed_kmh, rel=0.01)

    async def test_jittering_tracker_behaves_as_before(self):
        # Coordinates differ on every update (real GPS): the 09:39 update IS a fix, so the
        # move is measured over the 126 s since it (unchanged behaviour: ~233 km/h).
        ps = await _kia(1000.0, with_rereport=True, rereport_kind="jitter")
        assert 225 < ps.closing_speed_kmh < 240

    async def test_parked_tracker_resending_settles_to_stationary(self):
        # Review finding: re-sends of the final position must still settle direction (zero
        # delta), not freeze the last 'approaching' verdict / speed / ETA while it heartbeats.
        coord = _coord(150.0)
        p0, p1 = _pos(51.6), _pos(51.65)
        _arrive(coord, "b", _t("09:00:00"), None, p0)
        await _recalc(coord, _t("09:00:00"), 5000.0, p0)
        _arrive(coord, "b", _t("09:05:00"), p0, p1)
        await _recalc(coord, _t("09:05:00"), 4000.0, p1)
        ps = await _recalc(coord, _t("09:06:00"), 4000.0, p1)
        _arrive(coord, "b", _t("09:10:00"), p1, _pos(51.65, acc=11))
        assert coord._pending_updates == {B}
        ps = await _recalc(coord, _t("09:10:00"), 4000.0, p1)
        assert ps.direction == "stationary"
        assert ps.closing_speed_kmh == 0.0
        assert ps.eta_minutes is None
        # and the re-send did not move the position-fix clock
        assert ps.prev_update_b == _t("09:05:00")
        assert ps.last_pos_update_b == _t("09:05:00")


class TestBatching:
    @pytest.mark.parametrize("real_first", [True, False])
    async def test_real_fix_in_same_batch_wins(self, real_first):
        coord = _coord(150.0)
        p0, p1 = _pos(51.6), _pos(51.7)
        _arrive(coord, "b", _t("09:06:00"), None, p0)
        await _recalc(coord, _t("09:06:00"), 700.0, p0)
        same = _pos(51.7, acc=11)
        real, resend = (p0, p1), (p1, same)
        for old, new in [real, resend] if real_first else [resend, real]:
            _arrive(coord, "b", _t("09:41:33"), old, new)
        assert coord._pending_updates == {B}
        # the previous POSITION arrival, not the same-position re-send, is the silence start
        assert coord._pair_states[K].prev_update_b == _t("09:06:00")
        ps = await _recalc(coord, _t("09:41:33"), 8900.0, p1)
        assert 10 < ps.closing_speed_kmh < 20


class TestUpdatesStillCounted:
    def test_last_update_and_count_tick_on_same_position(self):
        coord = _coord(0.0)
        ps = coord._pair_states[K]
        p0 = _pos(51.6)
        _arrive(coord, "b", _t("09:06:00"), None, p0)
        _arrive(coord, "b", _t("09:10:00"), p0, _pos(51.6, acc=11))
        assert ps.last_update_b == _t("09:10:00")
        assert len(ps.updates_b) == 2
        assert ps.last_pos_update_b == _t("09:06:00")
        # side a goes through the same branch
        pa = State(A, "home", {"latitude": 1.0, "longitude": 2.0})
        _arrive(coord, "a", _t("09:06:00"), None, pa)
        _arrive(coord, "a", _t("09:12:00"), pa, State(A, "home", {**pa.attributes, "x": 1}))
        assert ps.last_update_a == _t("09:12:00")
        assert len(ps.updates_a) == 2
        assert ps.last_pos_update_a == _t("09:06:00")


def _st(state="home", lat=51.5, lon=-0.1, **extra):
    attrs = {"latitude": lat, "longitude": lon, **extra}
    return State(B, state, {k: v for k, v in attrs.items() if v is not None})


class TestSamePositionDefinition:
    def test_attribute_only_change_is_same_position(self):
        assert _same_position(_st(gps_accuracy=5), _st(gps_accuracy=9, battery=50))

    def test_int_and_float_equal_coordinates(self):
        assert _same_position(_st(lat=51, lon=-1), _st(lat=51.0, lon=-1.0))

    def test_state_change_is_a_real_fix(self):
        assert not _same_position(_st("not_home"), _st("home"))

    def test_different_latitude_or_longitude_is_a_real_fix(self):
        assert not _same_position(_st(), _st(lat=51.50001))
        assert not _same_position(_st(), _st(lon=-0.10001))

    def test_missing_coordinates_is_a_real_fix(self):
        assert not _same_position(_st(lat=None, lon=None), _st(lat=None, lon=None))
        assert not _same_position(_st(), _st(lon=None))

    def test_non_numeric_coordinates_is_a_real_fix(self):
        assert not _same_position(_st(lat="51.5"), _st(lat="51.5"))

    def test_no_old_or_new_state_is_a_real_fix(self):
        assert not _same_position(None, _st())
        assert not _same_position(_st(), None)


def _pos_a(acc=10):
    return State(A, "home", {"latitude": 51.5, "longitude": -0.1, "gps_accuracy": acc})


class TestTwoPhoneBatch:
    async def _drive(self, with_a_heartbeat):
        """A parks (real fix 06:00, then only same-position heartbeats); B moves 250 m per 30 s."""
        coord = _coord(150.0)
        pa, pb0, pb1, pb2 = _pos_a(), _pos(51.60), _pos(51.61), _pos(51.62)
        _arrive(coord, "a", _t("06:00:00"), None, pa)
        _arrive(coord, "b", _t("06:00:00"), None, pb0)
        await _recalc(coord, _t("06:00:00"), 5000.0, pb0)
        _arrive(coord, "b", _t("08:59:30"), pb0, pb1)
        await _recalc(coord, _t("08:59:30"), 4750.0, pb1)
        if with_a_heartbeat:
            _arrive(coord, "a", _t("09:00:00"), pa, _pos_a(acc=11))
        _arrive(coord, "b", _t("09:00:00"), pb1, pb2)
        return await _recalc(coord, _t("09:00:00"), 4500.0, pb2)

    async def test_parked_phones_heartbeat_does_not_stretch_other_phones_speed(self):
        # Review finding: A's hours-old position fix must not become B's speed interval.
        with_hb = await self._drive(True)
        without = await self._drive(False)
        assert without.closing_speed_kmh > 20
        assert with_hb.closing_speed_kmh == pytest.approx(without.closing_speed_kmh, rel=0.01)

    async def test_first_update_after_restart_being_same_position_keeps_speed_unknown(self):
        # A same-position re-send is not a position fix, so it must not seed the silence
        # clock: B's first REAL fix after a restart keeps the 'first fix' guard (no speed),
        # instead of dividing the move by the seconds since the re-send (115 km/h).
        coord = _coord(150.0)
        pa, pb = _pos_a(), _pos(51.6)
        _arrive(coord, "a", _t("09:00:00"), None, pa)
        _arrive(coord, "b", _t("09:00:00"), pb, _pos(51.6, acc=11))
        assert coord._pair_states[K].last_pos_update_b is None
        await _recalc(coord, _t("09:00:00"), 5000.0, pb)
        pb2 = _pos(51.7)
        _arrive(coord, "b", _t("09:00:30"), pb, pb2)
        ps = await _recalc(coord, _t("09:00:30"), 4000.0, pb2)
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh is None
        assert ps.eta_minutes is None
