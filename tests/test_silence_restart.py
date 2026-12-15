"""Per-side GPS silence (rate 0 after resync_silence_s) and the boot re-write after a restart."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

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
    _dists,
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
        assert [x[0] for x in coord._fixes[A]] == [_s(-60), _s(40), _s(70)]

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


# ---------------------------------------------------------------------------
# Restart through the real store: last accepted fix and Max speed rejection kept
# ---------------------------------------------------------------------------


async def _restart(old, sec, states):
    """Save `old` through the real store payload, then set up a new coordinator from it."""
    old.hass.is_stopping = False
    old._unloaded = False
    old._store = MagicMock(async_save=AsyncMock())
    with patch(f"{_CO}.dt_util.now", return_value=_s(sec)):
        await type(old)._async_save_state(old)
    payload = old._store.async_save.call_args.args[0]
    new = _coord(list(old._entities), resync_silence_s=old._resync_silence_s)
    new._max_speed_kmh = old._max_speed_kmh
    new.states.update(states)
    new._store = MagicMock(async_load=AsyncMock(return_value=payload))
    with (
        patch.object(new, "_async_save_state", new=AsyncMock()),
        patch(f"{_CO}.Debouncer"),
        patch(f"{_CO}.async_track_state_change_event"),
        patch(f"{_CO}.async_track_time_interval"),
        patch(f"{_CO}.dt_util.now", return_value=_s(sec)),
    ):
        await new.async_setup()
    return new


class TestRestartStore:
    async def test_two_restarts_keep_the_real_last_fix_time(self):
        """Offline phone across two restarts: its return is after a silence (no flight rate)."""
        coord = _coord([A, Z], resync_silence_s=1800.0, max_speed_kmh=1000.0)
        coord.states[Z] = _zone()
        await _fix(coord, A, -7200, 20000, key=KZ)
        await _fix(coord, A, -7170, 20000, key=KZ)
        states = {A: coord.states[A], Z: coord.states[Z]}
        coord = await _restart(coord, 0, states)
        await _fix(coord, A, 40, 20000, key=KZ)  # boot re-write
        coord = await _restart(coord, 300, states)
        assert [x[0] for x in coord._fixes[A]] == [_s(-7170)]
        await _fix(coord, A, 340, 20000, key=KZ)  # boot re-write again
        ps = await _fix(coord, A, 400, 10000, key=KZ)  # back online, 10 km nearer
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_rejected_fix_stays_rejected_across_a_restart(self):
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=150.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        await _fix(coord, A, 70, 100_000)  # glitch, rejected
        assert A in coord._rejected
        coord = await _restart(coord, 100, {A: coord.states[A], B: coord.states[B]})
        assert A in coord._rejected
        assert [round(x[0].timestamp() - _s(0).timestamp()) for x in coord._fixes[A]] == [60]
        ps = (await _recalc(coord, _s(100)))[K]
        assert ps.distance_m == pytest.approx(1500, abs=2)  # not the glitch
        await _fix(coord, A, 110, 100_000)  # boot re-write of the glitch: not a fix
        ps = await _fix(coord, A, 140, 1450)  # real fixes go on
        assert A not in coord._rejected
        assert ps.distance_m == pytest.approx(1450, abs=2)

    async def test_corrupt_saved_fixes_are_skipped(self):
        coord = _coord([A, B], resync_silence_s=1800.0)
        coord._store = MagicMock(
            async_load=AsyncMock(
                return_value={
                    "_fixes": {
                        A: ["bad"],
                        B: [None, 1, 2, 3, False],
                        "x": ["2026-12-15T12:00:00+00:00", "n", 0, None, 0],
                    }
                }
            )
        )
        await coord._async_load_state()
        assert coord._saved_fixes == {}

    async def test_boot_rewrite_leaves_the_shown_speed_alone(self):
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=1000.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 1000)
        await _fix(coord, A, 30, 1000)
        await _fix(coord, B, 40, 0)
        states = {A: coord.states[A], B: coord.states[B]}
        coord = await _restart(coord, 60, states)
        coord._pair_states[K].closing_speed_kmh = 0.0  # shown since the restart
        ps = await _fix(coord, A, 70, 1000)  # HA's boot re-write
        assert ps.closing_speed_kmh == 0.0

    @pytest.mark.parametrize("max_speed", [0.0, 100_000.0])
    async def test_rejection_rechecked_against_max_speed_as_set_now(self, max_speed):
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=150.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        await _fix(coord, A, 70, 100_000)  # rejected at 150 km/h
        coord._max_speed_kmh = max_speed  # options change reloads the entry
        coord = await _restart(coord, 100, {A: coord.states[A], B: coord.states[B]})
        assert A not in coord._rejected
        ps = (await _recalc(coord, _s(100)))[K]
        assert ps.distance_m == pytest.approx(100_000, rel=0.01)

    async def test_tracker_loading_after_setup_keeps_its_saved_fix(self):
        coord = _coord([A, Z], resync_silence_s=1800.0, max_speed_kmh=1000.0)
        coord.states[Z] = _zone()
        await _fix(coord, A, -7200, 20000, key=KZ)
        await _fix(coord, A, -7170, 20000, key=KZ)
        coord = await _restart(coord, 0, {Z: coord.states[Z]})  # A not loaded yet
        assert [x[0] for x in coord._fixes[A]] == [_s(-7170)]
        await _fix(coord, A, 40, 20000, key=KZ)  # its late write of the restored position
        assert [x[0] for x in coord._fixes[A]] == [_s(-7170)]
        ps = await _fix(coord, A, 400, 10000, key=KZ)
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_old_store_tracker_missing_at_setup(self):
        """Store from before 0.5.2 (no saved fix), tracker not loaded yet: no seed, no crash."""
        coord = _coord([A, Z], resync_silence_s=1800.0)
        coord.states[Z] = _zone()
        _restored(coord, A, -60)
        await _setup(coord, 0)
        assert A not in coord._fixes and A not in coord._restored
        await _fix(coord, A, 40, 20000, key=KZ)  # its first write: a normal fix
        assert [x[0] for x in coord._fixes[A]] == [_s(40)]

    async def test_rejection_kept_across_two_restarts(self):
        """The held fix is rechecked at its own time, not at the (re-write-moved) Last Update."""
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=150.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        await _fix(coord, A, 70, 6500)  # 5 km in 10 s: rejected
        states = {A: coord.states[A], B: coord.states[B]}
        coord = await _restart(coord, 1000, states)
        await _fix(coord, A, 1010, 6500)  # boot re-write of the glitch
        coord = await _restart(coord, 1100, states)
        assert A in coord._rejected
        ps = (await _recalc(coord, _s(1100)))[K]
        assert ps.distance_m == pytest.approx(1500, abs=2)

    async def test_late_tracker_with_a_saved_rejection(self):
        coord = _coord([A, B], resync_silence_s=1800.0, max_speed_kmh=150.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        await _fix(coord, A, 70, 100_000)  # rejected
        glitch = coord.states[A]
        coord = await _restart(coord, 100, {B: coord.states[B]})  # A not loaded yet
        assert A in coord._rejected
        _arrive(coord, glitch, _s(130))  # its late write: the rejected position
        assert A not in coord._pending_updates  # taken as HA's re-write, not a report
        assert A in coord._rejected
        assert coord._rejected[A][0] == _s(70)  # still the held fix at its own time
        assert [round(d) for d in _dists(coord, A)] == [1500]

    @pytest.mark.parametrize(
        ("max_speed", "gap_s", "silence"),
        [
            (500.0, 540, 1800.0),
            (0.0, 540, 1800.0),
            (500.0, 2000, 1800.0),
            (500.0, 1800, 1800.0),
            (500.0, 2000, 0.0),
        ],
    )
    async def test_held_fix_accepted_at_setup_joins_the_window(self, max_speed, gap_s, silence):
        coord = _coord([A, B], resync_silence_s=silence, max_speed_kmh=150.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        t = 60 + gap_s
        await _fix(coord, A, t, 50_000 if gap_s < 1800 else 200_000)  # rejected at 150 km/h
        assert A in coord._rejected
        coord._max_speed_kmh = max_speed  # options change reloads the entry
        far = coord.states[A]
        coord = await _restart(coord, t + 100, {A: far, B: coord.states[B]})
        assert A not in coord._rejected
        start = 50_000 if gap_s < 1800 else 200_000
        restarted = (
            0 < silence <= gap_s
        )  # the window starts again after a silence, as in _record_fix
        assert [round(d) for d in _dists(coord, A)] == ([start] if restarted else [1500, start])
        assert (A in coord._resumed) == restarted
        _arrive(coord, far, _s(t + 110))  # boot re-write of that position
        if restarted:  # accepted after a silence: counts as stopped, no rate over the gap
            ps = await _fix(coord, B, t + 120, 0)
            assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)
        ps = await _fix(coord, A, t + 160, start - 1000)  # then approaching at 60 km/h
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(1000 / 160 * 3.6, rel=0.05)
