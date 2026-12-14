"""Boot silence for the speed filter, and zone-bucket time during a resync hold (0.5.2).

Fix 1, prod 2026-12-13: HA booted while both persons were in Faro and only re-wrote them at the
same position (no fix), so prev_update stayed None. Italo's Dublin fix re-stamped the speed
baseline, and Dercy's first Dublin fix 114 s later was judged as 1824 km / 114 s → speed_filter
rejection, pair invalid for 1h48m. A device with no fix since boot is now measured from when
Entity Distance started listening (_listen_since). Same root on 2026-12-12: the Kia's first jump
after the boot was rejected, then accepted on a fix-less tick with a bogus 503 km/h.

Fix 2, prod: a resync hold on a pair not in proximity credited no zone-bucket time, so every hold
tick dropped ~1 min into Today Unaccounted.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.core import State
import pytest

from custom_components.entity_distance.coordinator import calc_bucket
from custom_components.entity_distance.models import pair_key
from tests.test_zone_nonfix_writes import _arrive, _coord, _recalc

P, Q, Z = "person.italo", "person.dercy", "zone.home"
CAR = "device_tracker.xceed_location"
K = pair_key(P, Q)

FARO = (37.0194, -7.9322)
DUBLIN = (53.4264, -6.2499)


def _t(hms, day="2026-12-13"):
    return datetime.fromisoformat(f"{day}T{hms}+00:00")


def _gps(e, lat, lon, acc=10):
    return State(e, "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": acc})


def _rewrite(coord, e, at):
    """Same-position write (not a fix): an equal copy of the current state."""
    old = coord.states[e]
    _arrive(coord, State(e, old.state, dict(old.attributes)), at)


# ---------------------------------------------------------------------------
# Fix 1: a device with no position fix since boot is measured from _listen_since
# ---------------------------------------------------------------------------


async def _flight(listen_since):
    """Prod 2026-12-13: both restored in Faro, only re-writes, then Italo and Dercy land."""
    coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=1000.0)
    boot = _t("20:54:33.600000")
    coord._listen_since = listen_since(boot)
    coord.states[P] = _gps(P, *FARO)
    coord.states[Q] = _gps(Q, FARO[0] + 0.001, FARO[1])
    await _recalc(coord, boot + timedelta(seconds=60))
    _rewrite(coord, P, boot + timedelta(minutes=10))
    await _recalc(coord, boot + timedelta(minutes=10))
    _rewrite(coord, Q, boot + timedelta(minutes=11))
    await _recalc(coord, boot + timedelta(minutes=11))
    ps = coord._pair_states[K]
    assert ps.prev_update_a is None and ps.prev_update_b is None  # no fix since boot
    _arrive(coord, _gps(P, *DUBLIN), _t("23:07:07"))
    ps = (await _recalc(coord, _t("23:07:07")))[K]
    assert ps.data_valid  # ~1824 km over the 2h12m since the first calc: plausible
    assert ps.distance_m > 1_800_000
    assert ps.closing_speed_kmh is None and ps.eta_minutes is None
    _arrive(coord, _gps(Q, DUBLIN[0] + 0.01, DUBLIN[1]), _t("23:09:01"))
    return (await _recalc(coord, _t("23:09:01")))[K]


class TestBootSilenceSpeedFilter:
    async def test_flight_landing_first_fix_after_boot_is_accepted(self):
        ps = await _flight(lambda boot: boot)
        # 1824 km over the 2h14m Dercy was silent since boot (~810 km/h), not over 114 s
        assert ps.data_valid
        assert ps.last_error is None
        assert ps.distance_m == pytest.approx(1112, abs=5)
        assert ps.last_fix_time == _t("23:09:01")
        # Dercy's silence is unknown, so the displacement is no speed
        assert ps.closing_speed_kmh is None
        assert ps.eta_minutes is None

    async def test_rejected_first_fix_after_boot_leaves_next_fix_speed_unknown(self):
        # Dercy's first fix after landing is coarse and rejected (accuracy filter, pair
        # kept in grace); her next good fix was still timed from the boot anchor and read
        # 872 km/h with a 2-min ETA. Its baseline stamp predates her first fix: unknown.
        coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=1000.0)
        coord._max_accuracy_m = 200.0
        boot = _t("20:54:33.600000")
        coord._listen_since = boot
        coord.states[P] = _gps(P, *DUBLIN)
        coord.states[Q] = _gps(Q, *FARO)
        await _recalc(coord, boot + timedelta(seconds=60))
        for i in range(1, 130):  # Italo at home, re-fixing every minute (~1 m jitter)
            at = boot + timedelta(minutes=1 + i)
            _arrive(coord, _gps(P, DUBLIN[0] + (i % 2) * 1e-5, DUBLIN[1]), at)
            await _recalc(coord, at)
        land = boot + timedelta(minutes=131)
        _arrive(coord, _gps(Q, DUBLIN[0] + 0.27, DUBLIN[1], acc=1000), land)
        ps = (await _recalc(coord, land))[K]
        assert ps.last_error.startswith("accuracy_filter")
        _arrive(coord, _gps(Q, DUBLIN[0] + 0.26, DUBLIN[1]), land + timedelta(seconds=60))
        ps = (await _recalc(coord, land + timedelta(seconds=60)))[K]
        assert ps.data_valid
        assert ps.closing_speed_kmh is None and ps.eta_minutes is None

    async def test_listen_since_none_keeps_old_behaviour(self):
        coord = _coord([P, Q])
        assert coord._listen_since is None  # class default before setup
        ps = await _flight(lambda boot: None)
        # measured from Italo's move 114 s earlier: 57,000 km/h → rejected
        assert not ps.data_valid
        assert ps.last_error == "speed_filter"

    async def test_first_fix_shortly_after_boot_is_judged_over_time_since_boot(self):
        errors = {}
        for jump_m in (30_000.0, 1_000_000.0):
            coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=1000.0)
            boot = _t("20:54:00")
            coord._listen_since = boot
            coord.states[P] = _gps(P, 51.5, -0.1)
            coord.states[Q] = _gps(Q, 51.501, -0.1)
            await _recalc(coord, boot + timedelta(seconds=30), 100.0)  # speed baseline
            _arrive(coord, _gps(Q, 51.9, -0.1), boot + timedelta(seconds=120))
            ps = (await _recalc(coord, boot + timedelta(seconds=120), jump_m))[K]
            assert ps.data_valid is (ps.last_error is None)
            errors[jump_m] = ps.last_error
        # 30 km / 120 s since boot = 900 km/h (from the first calc, 90 s: 1200 km/h)
        assert errors[30_000.0] is None
        # a genuine teleport is 30,000 km/h even over the whole time since boot
        assert errors[1_000_000.0] == "speed_filter"

    async def test_zone_side_never_uses_listen_since(self):
        """A zone edit is judged over the speed baseline; a GPS device over its boot silence."""
        boot = _t("20:00:00")
        t1 = boot + timedelta(hours=3)
        results = {}
        for other in (Z, Q):
            coord = _coord([P, other], resync_silence_s=0.0, max_speed_kmh=1000.0)
            coord._listen_since = boot
            coord.states[P] = _gps(P, 51.6, -0.1)
            coord.states[other] = (
                State(Z, "0", {"latitude": 51.5, "longitude": -0.1, "radius": 100})
                if other == Z
                else _gps(Q, 51.5, -0.1)
            )
            await _recalc(coord, boot + timedelta(seconds=60), 11_000.0)
            _arrive(coord, _gps(P, 51.59, -0.1), t1)  # P's move re-stamps the baseline
            await _recalc(coord, t1, 10_000.0)
            old = coord.states[other]
            moved = State(other, old.state, {**old.attributes, "latitude": 51.41})
            _arrive(coord, moved, t1 + timedelta(seconds=30))
            assert coord._pending_fixes == {other}
            k = pair_key(P, other)
            ps = (await _recalc(coord, t1 + timedelta(seconds=30), 20_000.0))[k]
            assert getattr(ps, f"prev_update_{'a' if k[0] == other else 'b'}") is None
            results[other] = ps.last_error
        # zone: 10 km / 30 s = 1200 km/h (its None prev_update is not "silent since boot")
        assert results[Z] == "speed_filter"
        # GPS device: 10 km over the 3 h since boot
        assert results[Q] is None

    async def test_car_first_jump_long_after_boot_accepted_without_bogus_speed(self):
        """Prod 2026-12-12 03:54:15: Kia (no fix since 20:08 boot) jumped 12.2 km."""
        coord = _coord([Q, CAR], resync_silence_s=0.0, max_speed_kmh=1000.0)
        k = pair_key(Q, CAR)
        coord._listen_since = _t("20:08:40.400000", "2026-12-11")
        coord.states[Q] = _gps(Q, 51.5, -0.1)
        coord.states[CAR] = _gps(CAR, 51.5, -0.1)
        await _recalc(coord, _t("20:09:40", "2026-12-11"), 20.0)
        _arrive(coord, _gps(Q, 51.501, -0.1), _t("03:50:00", "2026-12-12"))
        await _recalc(coord, _t("03:50:00", "2026-12-12"), 100.0)
        _arrive(coord, _gps(Q, 51.505, -0.1), _t("03:53:45", "2026-12-12"))
        await _recalc(coord, _t("03:53:45", "2026-12-12"), 600.0)  # re-stamps the baseline
        _arrive(coord, _gps(CAR, 51.6, -0.1), _t("03:54:15", "2026-12-12"))
        ps = (await _recalc(coord, _t("03:54:15", "2026-12-12"), 12_800.0))[k]
        # accepted on the fix tick (was 12.2 km / 30 s → speed_filter), speed unknown
        assert ps.data_valid
        assert ps.last_fix_time == _t("03:54:15", "2026-12-12")
        assert ps.closing_speed_kmh is None and ps.eta_minutes is None
        # fix-less tick: nothing re-judged, the speed stays unknown
        ps = (await _recalc(coord, _t("03:55:10", "2026-12-12"), 12_800.0))[k]
        assert ps.data_valid
        assert ps.closing_speed_kmh is None and ps.eta_minutes is None
        # next real fix: a 100 m delta from the car's jump baseline over Dercy's own 150 s
        # silence (since 03:53:45), not the 12 km jump over seconds
        _arrive(coord, _gps(Q, 51.506, -0.1), _t("03:56:15", "2026-12-12"))
        ps = (await _recalc(coord, _t("03:56:15", "2026-12-12"), 12_700.0))[k]
        assert ps.data_valid
        assert ps.closing_speed_kmh == pytest.approx(100 / 150 * 3.6)


# ---------------------------------------------------------------------------
# Fix 2: a resync hold credits zone-bucket time whether or not in proximity
# ---------------------------------------------------------------------------


async def _hold_run(dist):
    """Fix at t0, fix-less 1-min ticks to t0+960; silence 300 s → hold t0+300..t0+900."""
    coord = _coord([P, Q], resync_silence_s=300.0)
    coord._resync_hold_s = 600.0
    t0 = _t("12:00:00")
    coord.states[P] = _gps(P, 51.5, -0.1)
    _arrive(coord, coord.states[P], t0 - timedelta(seconds=1))
    _arrive(coord, _gps(Q, 51.6, -0.1), t0)
    await _recalc(coord, t0, dist)
    holds, totals = [], []
    for i in range(1, 17):
        ps = (await _recalc(coord, t0 + timedelta(seconds=60 * i), dist))[K]
        holds.append(coord._resync_holding[K])
        totals.append((sum(ps.today_zone_seconds.values()), ps.today_proximity_seconds))
    return coord, ps, holds, totals


class TestHoldZoneTime:
    async def test_hold_not_in_proximity_credits_zone_time_only(self):
        coord, ps, holds, totals = await _hold_run(5000.0)
        assert not ps.proximity
        # hold ticks are t0+300 .. t0+840; t0+900 is the expiry (normal) tick
        assert holds == [False] * 4 + [True] * 10 + [False] * 2
        # every tick, hold or not, adds exactly its 60 s to the current bucket
        assert totals == [(60.0 * i, 0.0) for i in range(1, 17)]
        assert ps.today_zone_seconds == {calc_bucket(5000.0, coord._bucket_thresholds): 960.0}

    async def test_hold_in_and_out_of_proximity_both_match_wall_time(self):
        _, near, _, near_totals = await _hold_run(100.0)
        _, far, _, far_totals = await _hold_run(5000.0)
        assert near.proximity and not far.proximity
        # in proximity both counters run (existing); out of it only the zone bucket
        assert near_totals == [(60.0 * i, 60.0 * i) for i in range(1, 17)]
        assert far_totals == [(60.0 * i, 0.0) for i in range(1, 17)]

    async def test_hold_across_midnight_credits_new_day_from_midnight_only(self):
        """A hold tick after midnight must not add to yesterday's dict (which the Today
        sensors still show); the first tick after the hold resets and credits midnight→now."""
        coord = _coord([P, Q], resync_silence_s=300.0)
        coord._resync_hold_s = 600.0
        t0 = _t("23:50:00", "2026-12-12")
        coord.states[P] = _gps(P, 51.5, -0.1)
        _arrive(coord, coord.states[P], t0 - timedelta(seconds=1))
        _arrive(coord, _gps(Q, 51.6, -0.1), t0)
        await _recalc(coord, t0, 5000.0)
        midnight = _t("00:00:00")
        for i in range(1, 17):  # hold t0+300 .. t0+840 spans midnight (t0+600)
            now = t0 + timedelta(seconds=60 * i)
            ps = (await _recalc(coord, now, 5000.0))[K]
            total = sum(ps.today_zone_seconds.values())
            if ps.today_reset_date == midnight.date():
                assert total == (now - midnight).total_seconds()
            else:  # still yesterday's dict: never more than yesterday's wall time
                assert total <= (midnight - t0).total_seconds()
        assert ps.today_reset_date == midnight.date()
        assert sum(ps.today_zone_seconds.values()) == 360.0


class TestBootSilenceZonePair:
    async def test_first_fix_after_boot_vs_zone_has_no_speed(self):
        """Prod 2026-12-13: Italo's landing vs zone.home, measured from boot, read 815 km/h
        approaching with a 1-min ETA. Speed/ETA unknown on that fix; the next one has it."""
        for listen in (True, False):
            coord = _coord([P, Z], resync_silence_s=0.0, max_speed_kmh=1000.0)
            k = pair_key(P, Z)
            boot = _t("20:54:33")
            coord._listen_since = boot if listen else None
            coord.states[P] = _gps(P, *FARO)
            coord.states[Z] = State(Z, "0", {"latitude": 53.35, "longitude": -6.26, "radius": 100})
            await _recalc(coord, boot + timedelta(seconds=60), 1_830_000.0)
            # same-position re-write after boot: seeds the direction baseline, no fix
            _rewrite(coord, P, boot + timedelta(minutes=10))
            ps = (await _recalc(coord, boot + timedelta(minutes=10), 1_830_000.0))[k]
            assert ps.last_fix_time is not None and ps.prev_update_a is None
            _arrive(coord, _gps(P, *DUBLIN), _t("23:07:07"))
            ps = (await _recalc(coord, _t("23:07:07"), 12_700.0))[k]
            assert ps.data_valid
            assert ps.direction == "approaching"  # 1817 km closer: a confident move
            if listen:
                assert ps.closing_speed_kmh is None and ps.eta_minutes is None
            else:  # pre-0.5.2 (no boot anchor): the bogus speed from the zone baseline
                assert ps.closing_speed_kmh > 0
            _arrive(coord, _gps(P, DUBLIN[0] - 0.01, DUBLIN[1]), _t("23:09:07"))
            ps = (await _recalc(coord, _t("23:09:07"), 11_500.0))[k]
            assert ps.closing_speed_kmh == pytest.approx(1200 / 120 * 3.6)  # raw delta rate
