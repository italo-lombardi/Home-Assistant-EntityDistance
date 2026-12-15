"""Per-side GPS silence (rate 0 after resync_silence_s) and the boot re-write after a restart."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tests.test_slope_rules import (
    _CO,
    KZ,
    A,
    B,
    K,
    Z,
    _arrive,
    _at,
    _coord,
    _fix,
    _home,
    _recalc,
    _s,
    _zone,
)


async def _setup(coord, sec):
    """Real async_setup (store, debouncer and listeners stubbed): the restart point."""
    with (
        patch.object(coord, "_async_load_state", new=AsyncMock()),
        patch.object(coord, "_async_save_state", new=AsyncMock()),
        patch(f"{_CO}.Debouncer"),
        patch(f"{_CO}.async_track_state_change_event"),
        patch(f"{_CO}.async_track_time_interval"),
        patch(f"{_CO}.dt_util.now", return_value=_s(sec)),
    ):
        await coord.async_setup()


# ---------------------------------------------------------------------------
# F-A: a sparse mover is not hidden by a partner or zone event
# ---------------------------------------------------------------------------


class TestSparseMover:
    @pytest.mark.parametrize("silence_s", [1800.0, 0.0])
    async def test_zone_occupancy_change_keeps_sparse_mover(self, silence_s):
        coord = _coord([A, Z], resync_silence_s=silence_s, max_speed_kmh=1000.0)
        _arrive(coord, _zone(), _s(0))
        for i, t in enumerate((0, 100, 200)):  # 15 m/s toward the zone, a fix every 100 s
            ps = await _fix(coord, A, t, 20000 - 1500 * i, key=KZ)
        assert ps.direction == "approaching"
        _arrive(coord, _zone(state="1"), _s(500))  # someone else enters the zone
        ps = (await _recalc(coord, _s(500)))[KZ]
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(54.0, rel=0.02)

    async def test_burst_then_sparse_vs_reporting_partner(self):
        """A 10 s burst restarts the list after a silence; the partner's next fix 1 s later."""
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=1000.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 9000)
        await _fix(coord, A, 10, 8850)  # 15 m/s
        ps = await _fix(coord, B, 11, 0)
        assert ps.direction == "approaching"
        ps = await _fix(coord, B, 400, 0)  # A silent 390 s, far longer than its 10 s span
        assert ps.direction == "approaching"


# ---------------------------------------------------------------------------
# A parked device that went silent: rate 0 at resync_silence_s, also on the tick
# ---------------------------------------------------------------------------


class TestSilentSide:
    async def test_tick_recalculates_the_side_that_just_went_silent(self):
        coord = _coord([A, B], resync_silence_s=1800.0)
        coord._resync_hold_s = 0.0
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 3000)
        await _fix(coord, A, 30, 2750)
        _arrive(coord, _at(B, 0), _s(1000))  # partner keeps the pair from the all-sides rule
        await _recalc(coord, _s(1000))
        assert (await _recalc(coord, _s(1800)))[K].direction == "approaching"  # tick
        ps = (await _recalc(coord, _s(1830)))[K]  # tick: A silent 1800 s
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)
        assert coord._resync_holding[K] is False  # B reported at 1000: not all silent
        assert coord._silent == {A}
        _arrive(coord, _at(A, 2500), _s(1900))  # a fix after the silence: rate 0 again
        ps = (await _recalc(coord, _s(1900)))[K]
        assert A not in coord._silent
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_single_fix_side_counts_as_stopped_once_silent(self):
        coord = _coord([A, Z], resync_silence_s=600.0)
        coord.states[Z] = _zone()
        ps = coord._pair_states[KZ]
        ps.direction = "approaching"  # restored
        await _fix(coord, A, 0, 3000, key=KZ)  # first fix since the restart: no rate yet
        assert (await _recalc(coord, _s(600)))[KZ].direction == "approaching"
        ps = (await _recalc(coord, _s(660)))[KZ]  # GPS silence 600 s + freeze 60 s
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_zone_centre_side_has_no_silence(self):
        coord = _coord([A, B], resync_silence_s=600.0)
        coord.states[Z] = _zone()
        _arrive(coord, _at(B, 0), _s(0))
        _arrive(coord, _home(A), _s(0))
        await _recalc(coord, _s(0))
        await _recalc(coord, _s(700))
        assert A not in coord._silent


# ---------------------------------------------------------------------------
# F-B: HA's boot re-write of the pre-restart position
# ---------------------------------------------------------------------------


def _restored(coord, entity, sec):
    """The store's last update of `entity` before the restart (as _async_load_state sets it)."""
    for k in coord._entity_to_pairs[entity]:
        ps = coord._pair_states[k]
        setattr(ps, "restored_update_a" if k[0] == entity else "restored_update_b", _s(sec))


class TestBootRewrite:
    async def _restart_car(self, last_update_s):
        """Car at 25 m/s (90 km/h) toward the zone; its last fix before the restart at -60 s."""
        coord = _coord([A, Z], resync_silence_s=1800.0, max_speed_kmh=1000.0)
        coord.states[Z] = _zone()
        coord.states[A] = _at(A, 20000)  # HA's restored state at setup
        if last_update_s is not None:
            _restored(coord, A, last_update_s)
        await _setup(coord, 0)
        await _fix(coord, A, 40, 20000, key=KZ)  # boot re-write of the same position
        return coord

    async def test_first_real_fix_after_restart_rate_over_real_time(self):
        coord = await self._restart_car(-60)
        assert [x[0] for x in coord._fixes[A]] == [_s(-60)]
        ps = await _fix(coord, A, 60, 17000, key=KZ)  # 3000 m in the real 120 s
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(90.0, rel=0.02)  # not 540

    async def test_restart_without_stored_update_rewrite_is_not_a_fix(self):
        coord = await self._restart_car(None)
        assert coord._fixes.get(A, []) == []
        ps = await _fix(coord, A, 60, 17000, key=KZ)
        assert ps.closing_speed_kmh is None  # first fix since the restart
        ps = await _fix(coord, A, 70, 16750, key=KZ)
        assert ps.closing_speed_kmh == pytest.approx(90.0, rel=0.02)

    @pytest.mark.parametrize("last_update_s", [-300, None])
    async def test_parked_device_resending_its_position_reaches_stationary(self, last_update_s):
        coord = _coord([A, B], resync_silence_s=1800.0)
        coord.states[A], coord.states[B] = _at(A, 1000), _at(B, 0)
        if last_update_s is not None:
            _restored(coord, A, last_update_s)
        await _setup(coord, 0)
        _arrive(coord, _at(B, 0), _s(10))
        await _fix(coord, A, 40, 1000)  # boot re-write
        ps = await _fix(coord, A, 200, 1000)  # a real re-send of the same position
        if last_update_s is None:
            assert ps.closing_speed_kmh is None  # first fix since the restart
            ps = await _fix(coord, A, 400, 1000)
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_only_the_first_arrival_is_checked(self):
        coord = _coord([A, B], resync_silence_s=1800.0)
        coord.states[A], coord.states[B] = _at(A, 1000), _at(B, 0)
        _restored(coord, A, -60)
        await _setup(coord, 0)
        assert A in coord._restored and B in coord._restored
        await _fix(coord, A, 40, 900)  # a new position first
        assert A not in coord._restored
        await _fix(coord, A, 70, 1000)  # back at the restored position: a real fix
        assert [x[0] for x in coord._fixes[A]] == [_s(40), _s(70)]

    async def test_zone_and_scanner_positions_are_not_kept(self):
        coord = _coord([A, Z], resync_silence_s=1800.0)
        coord.states[Z] = _zone()
        coord.states[A] = _home(A)  # scanner: zone-centre position
        await _setup(coord, 0)
        assert coord._restored == {}

    async def test_missing_entity_at_setup(self):
        coord = _coord([A, B], resync_silence_s=1800.0)
        coord.states[B] = _at(B, 0)  # A's integration not loaded yet
        await _setup(coord, 0)
        assert set(coord._restored) == {B}
