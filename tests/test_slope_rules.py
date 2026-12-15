"""One test per 0.5.2 direction / speed / ETA rule, through the real intake path.

Each device keeps its fixes of the last 120 s plus the one just before, stamped at arrival.
A side's rate is the least-squares slope of its distance to the other side; zones are 0.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
from unittest.mock import patch

from homeassistant.core import State
import pytest

from custom_components.entity_distance.coordinator import _pace
from custom_components.entity_distance.models import pair_key
from tests.test_zone_nonfix_writes import _arrive, _coord, _person, _recalc, _zone

A, B, Z = "person.a", "person.b", "zone.home"
K, KZ = pair_key(A, B), pair_key(A, Z)
M = 1 / 111_250.0  # degrees of latitude per metre near 51.5 N
T0 = datetime.fromisoformat("2026-12-15T12:00:00+00:00")
_CO = "custom_components.entity_distance.coordinator"


def _s(sec):
    return T0 + timedelta(seconds=sec)


def _at(entity, dist_m, acc=10):
    """Position dist_m north of 51.5 N (where B and the zone stay)."""
    return _person(entity, 51.5 + dist_m * M, acc=acc)


def _home(entity):
    """A scanner person at home: no GPS, resolves to the zone centre."""
    return State(entity, "home", {})


async def _pair(**opts):
    """A vs B; B parked at 51.5 and reported once at T0."""
    coord = _coord([A, B], **{"resync_silence_s": 0.0, **opts})
    _arrive(coord, _at(B, 0), T0)
    return coord


def _dists(coord, entity):
    """Distances (m) north of 51.5 N of the entity's kept fixes."""
    return [(f[1] - 51.5) / M for f in coord._fixes[entity]]


async def _fix(coord, entity, sec, dist_m, acc=10, key=K):
    _arrive(coord, _at(entity, dist_m, acc), _s(sec))
    return (await _recalc(coord, _s(sec)))[key]


# ---------------------------------------------------------------------------
# Rule 2: accuracy
# ---------------------------------------------------------------------------


class TestAccuracy:
    async def test_fix_over_max_accuracy_left_out_and_pair_invalid(self):
        coord = await _pair()
        coord._max_accuracy_m = 50.0
        await _fix(coord, A, 0, 1000)
        ps = await _fix(coord, A, 60, 500, acc=80)
        assert len(coord._fixes[A]) == 1
        assert ps.data_valid is False
        assert ps.last_error == "accuracy_filter_a"

    @pytest.mark.parametrize("acc", [0, None])
    async def test_accuracy_0_or_missing_uses_15_m_floor(self, acc):
        # 10 s span: noise line 15 m / 10 s = 1.5 m/s.
        coord = await _pair()
        await _fix(coord, A, 0, 1000, acc=acc)
        assert (await _fix(coord, A, 10, 988, acc=acc)).direction == "stationary"
        coord = await _pair()
        await _fix(coord, A, 0, 1000, acc=acc)
        assert (await _fix(coord, A, 10, 982, acc=acc)).direction == "approaching"

    async def test_noise_line_is_2x_mean_accuracy(self):
        # acc 10: 20 m / 10 s = 2 m/s.
        coord = await _pair()
        await _fix(coord, A, 0, 1000)
        assert (await _fix(coord, A, 10, 982)).direction == "stationary"
        coord = await _pair()
        await _fix(coord, A, 0, 1000)
        assert (await _fix(coord, A, 10, 978)).direction == "approaching"


# ---------------------------------------------------------------------------
# Rule 3: teleport check per device
# ---------------------------------------------------------------------------


class TestTeleport:
    async def test_rejected_fix_is_ignored(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        before = await _fix(coord, A, 60, 1500)
        shown = (before.distance_m, before.direction, before.closing_speed_kmh)
        ps = await _fix(coord, A, 70, 100_000)  # ~35000 km/h
        assert A in coord._rejected
        assert len(coord._fixes[A]) == 2
        assert ps.data_valid is True
        assert ps.last_error is None
        assert (ps.distance_m, ps.direction, ps.closing_speed_kmh) == shown

    async def test_jump_judged_over_own_silence_and_recovers(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 10, 100_000)
        await _fix(coord, A, 20, 100_000)
        assert A in coord._rejected  # still too fast from the last accepted fix
        # 98 km over ~40 min since the last ACCEPTED fix = ~147 km/h: plausible.
        ps = await _fix(coord, A, 2400, 100_000)
        assert A not in coord._rejected
        assert ps.distance_m == pytest.approx(100_000, rel=0.01)

    async def test_both_accuracies_are_subtracted(self):
        # 300 m in 10 s = 108 km/h; max 72 km/h allows 200 m, plus 2 x 60 m accuracy = 320 m.
        coord = await _pair(max_speed_kmh=72.0)
        await _fix(coord, A, 0, 2000, acc=60)
        await _fix(coord, A, 10, 1700, acc=60)
        assert A not in coord._rejected
        await _fix(coord, A, 20, 1300, acc=60)  # 400 m > 320 m
        assert A in coord._rejected

    async def test_bad_fix_does_not_get_the_good_one_rejected(self):
        """Dercy 2026-12-15 19:22: a stale acc-100 fix, then the real one 1.4 s later."""
        coord = await _pair(max_speed_kmh=1000.0)
        await _fix(coord, A, 0, 184, acc=21)
        await _fix(coord, A, 180.42, 81, acc=100)  # stale
        await _fix(coord, A, 181.79, 733, acc=52)  # real, too far from the stale one
        assert A in coord._rejected
        ps = await _fix(coord, A, 253.0, 1392, acc=48)  # nearer to the rejected fix
        assert A not in coord._rejected
        assert [round(d) for d in _dists(coord, A)] == [184, 733, 1392]
        assert ps.direction == "diverging"
        assert ps.closing_speed_kmh == pytest.approx(33.3, abs=1)

    async def test_glitch_stays_rejected_when_next_fix_agrees_with_the_last(self):
        coord = await _pair(max_speed_kmh=1000.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1990)
        await _fix(coord, A, 61, 1340)  # glitch: 650 m in 1 s
        assert A in coord._rejected
        await _fix(coord, A, 70, 1985)
        assert A not in coord._rejected
        assert [round(d) for d in _dists(coord, A)] == [2000, 1990, 1985]

    async def test_rejected_fix_needs_max_speed_from_the_fix_before(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 10, 2000)
        await _fix(coord, A, 20, 100_000)
        await _fix(coord, A, 30, 100_000)  # agrees with the rejected fix, still impossible
        assert A in coord._rejected
        assert [round(d) for d in _dists(coord, A)] == [2000, 2000]

    async def test_impossible_next_fix_does_not_promote_a_glitch(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1990)
        await _fix(coord, A, 61, 1340)  # glitch 1: 650 m in 1 s
        ps = await _fix(coord, A, 70, 700)  # glitch 2: impossible from glitch 1 too
        assert A in coord._rejected
        assert [round(d) for d in _dists(coord, A)] == [2000, 1990]
        assert ps.direction == "stationary"

    async def test_rejected_fix_leaves_gps_extras_alone(self):
        coord = await _pair(max_speed_kmh=1000.0)
        attrs = {"longitude": -0.1, "gps_accuracy": 10, "vertical_accuracy": 5}
        for sec, dist, alt, course in ((0, 1000, 100, 90), (65, 1_000_000, 9000, 270)):
            pos = {"latitude": 51.5 + dist * M, "altitude": alt, "course": course}
            _arrive(coord, State(A, "not_home", {**attrs, **pos}), _s(sec))
            ps = (await _recalc(coord, _s(sec)))[K]
        assert A in coord._rejected
        assert (ps.altitude_a_m, ps.vertical_accuracy_a_m) == (100.0, 5.0)
        assert ps.heading_a_deg == 90

    async def test_rejected_stale_home_fix_sets_no_home_elevation(self):
        coord = await _pair(max_speed_kmh=150.0)
        coord.hass.config.elevation = 300
        await _fix(coord, A, 0, 19_500)
        _arrive(
            coord,
            State(A, "home", {"latitude": 51.5, "longitude": -0.1, "gps_accuracy": 10}),
            _s(10),
        )
        ps = (await _recalc(coord, _s(10)))[K]
        assert A in coord._rejected
        assert ps.altitude_a_m is None

    async def test_gps_dropout_keeps_the_list_and_the_max_speed_check(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 30, 1500)
        _arrive(coord, State(A, "not_home", {"source_type": "gps"}), _s(40))  # no position
        assert len(coord._fixes[A]) == 2
        ps = await _fix(coord, A, 45, 300_000)  # teleport right after the dropout
        assert A in coord._rejected
        ps = await _fix(coord, A, 60, 1250)
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(45, rel=0.02)  # slope over 0/30/60 s

    async def test_rejection_stands_through_a_gps_dropout(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 30, 1500)
        await _fix(coord, A, 40, 300_000)  # rejected
        _arrive(coord, State(A, "not_home", {"source_type": "gps"}), _s(45))  # dropout
        assert A in coord._rejected
        await _fix(coord, A, 50, 300_100)  # the same glitch again, near the held one
        assert A in coord._rejected
        assert [round(d) for d in _dists(coord, A)] == [2000, 1500]

    async def test_rejected_fix_on_a_one_fix_side_keeps_speed_and_eta(self):
        coord = await _pair(max_speed_kmh=150.0)
        await _fix(coord, A, 0, 5000)  # A: one fix (e.g. its first after a restart)
        await _fix(coord, B, 10, 0)
        before = await _fix(coord, B, 40, 300)  # B moves 300 m toward A in 30 s
        shown = (before.direction, before.closing_speed_kmh, before.eta_minutes)
        assert shown[0] == "approaching" and shown[1]
        ps = await _fix(coord, A, 50, 200_000)  # rejected glitch
        assert A in coord._rejected
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == shown

    @pytest.mark.parametrize("side", [A, B])
    async def test_rejected_fix_keeps_home_elevation(self, side):
        coord = _coord([A, B], resync_silence_s=0.0, max_speed_kmh=150.0)
        other = B if side == A else A
        _arrive(coord, _at(other, 0), T0)
        coord._max_vertical_accuracy_m = 100.0
        coord.hass.config.elevation = 50
        attrs = {"longitude": -0.1, "gps_accuracy": 10, "vertical_accuracy": 300}
        for sec, dist in ((0, 1000), (10, 200_000)):
            _arrive(coord, State(side, "home", {**attrs, "latitude": 51.5 + dist * M}), _s(sec))
            ps = (await _recalc(coord, _s(sec)))[K]
        assert side in coord._rejected
        assert (ps.altitude_a_m if side == A else ps.altitude_b_m) == 50.0

    def test_pace_same_time_is_infinite(self):
        f = (T0, 53.3, -6.2, 10.0)
        assert _pace(f, f) == math.inf

    async def test_max_speed_0_is_off(self):
        coord = await _pair(max_speed_kmh=0.0)
        await _fix(coord, A, 0, 2000)
        ps = await _fix(coord, A, 10, 102_000)  # 100 km in 10 s
        assert not coord._rejected
        assert ps.direction == "diverging"
        assert ps.closing_speed_kmh == pytest.approx(36_000, rel=0.01)

    async def test_rejected_fix_does_not_freeze_the_pair(self):
        """Only the rejected device is held at its last accepted fix; the pair goes on."""
        coord = _coord([A, B], resync_silence_s=600.0)
        _arrive(coord, _at(B, 0), T0)
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 60, 1500)
        await _fix(coord, A, 70, 100_000)  # rejected
        assert A in coord._rejected
        ps = await _fix(coord, B, 100, 500)  # the partner's move is shown
        assert ps.distance_m == pytest.approx(1000, abs=2)
        assert ps.accuracy_a == 10
        # Both silent: silence + freeze still run (Stationary, speed 0).
        await _recalc(coord, _s(701))
        ps = (await _recalc(coord, _s(762)))[K]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)
        # The day still rolls after midnight (on the tick after the new freeze).
        await _recalc(coord, T0 + timedelta(hours=12, seconds=30))
        ps = (await _recalc(coord, T0 + timedelta(hours=12, seconds=91)))[K]
        assert ps.today_reset_date == (T0 + timedelta(days=1)).date()

    async def test_fix_over_max_accuracy_after_rejection_invalidates(self):
        coord = await _pair()
        coord._max_accuracy_m = 50.0
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 10, 100_000)
        assert A in coord._rejected
        ps = await _fix(coord, A, 20, 1900, acc=80)
        assert A not in coord._rejected
        assert ps.last_error == "accuracy_filter_a"

    async def test_zone_centre_position_resets_rejection(self):
        coord = await _pair(max_speed_kmh=150.0)
        coord.states[Z] = _zone()
        await _fix(coord, A, 0, 2000)
        await _fix(coord, A, 10, 100_000)
        _arrive(coord, _home(A), _s(20))
        assert A not in coord._rejected
        assert coord._fixes[A] == []


# ---------------------------------------------------------------------------
# ha_distance returns None for near-antipodal points: never crash
# ---------------------------------------------------------------------------


class TestHaDistanceNone:
    async def test_antipodal_fix_history_never_crashes(self):
        coord = _coord([A, B], resync_silence_s=0.0, max_speed_kmh=150.0)
        _arrive(coord, State(B, "not_home", {"latitude": 0.0, "longitude": 180.0}), _s(0))
        _arrive(coord, State(A, "not_home", {"latitude": 0.0, "longitude": 0.0}), _s(0))
        # The jump from the antipode can't be measured: accepted, not a crash.
        _arrive(coord, State(A, "not_home", {"latitude": 0.5, "longitude": 179.7}), _s(60))
        assert len(coord._fixes[A]) == 2
        ps = (await _recalc(coord, _s(60)))[K]
        # A's old fix has no distance to B: no rate, speed/ETA unknown.
        assert ps.data_valid is True
        assert ps.closing_speed_kmh is None
        assert ps.eta_minutes is None

    async def test_pair_distance_none_invalidates(self):
        coord = await _pair()
        _arrive(coord, _at(A, 1000), _s(0))
        with patch(f"{_CO}.ha_distance", return_value=None):
            ps = (await _recalc(coord, _s(0)))[K]
        assert ps.last_error == "ha_distance_invalid"


# ---------------------------------------------------------------------------
# Rules 4-7: side rates, no rate yet, noise line, speed and ETA
# ---------------------------------------------------------------------------


class TestRates:
    async def test_pair_rate_is_sum_of_side_rates(self):
        # Both drive toward each other at 30 km/h (250 m / 30 s): closing 60 km/h.
        coord = _coord([A, B], resync_silence_s=0.0)
        _arrive(coord, _at(A, 5000), _s(0))
        _arrive(coord, _at(B, 0), _s(0))
        _arrive(coord, _at(A, 4750), _s(30))
        _arrive(coord, _at(B, 250), _s(30))
        ps = (await _recalc(coord, _s(30)))[K]
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(60.0, rel=0.02)
        assert ps.eta_minutes == pytest.approx(ps.distance_m / (60 / 3.6) / 60, rel=0.02)

    async def test_speed_is_raw_rate(self):
        # 300 m / 60 s = 18.0 km/h, nothing subtracted for accuracy.
        coord = await _pair()
        await _fix(coord, A, 0, 1300, acc=40)
        ps = await _fix(coord, A, 60, 1000, acc=40)
        assert ps.closing_speed_kmh == pytest.approx(18.0, rel=0.01)

    async def test_one_fix_commits(self):
        coord = await _pair()
        await _fix(coord, A, 0, 1000)
        ps = await _fix(coord, A, 30, 900)
        assert ps.direction == "approaching"

    async def test_eta_capped_at_1440_min(self):
        # 40 m / 120 s = 1.2 km/h at 100 km: 5000 min, capped.
        coord = await _pair()
        await _fix(coord, A, 0, 100_040, acc=0)
        ps = await _fix(coord, A, 120, 100_000, acc=0)
        assert ps.direction == "approaching"
        assert ps.eta_minutes == 1440.0

    async def test_zero_time_span_has_no_rate(self):
        coord = await _pair()
        _arrive(coord, _at(A, 1000), _s(0))
        _arrive(coord, _at(A, 500), _s(0))
        ps = (await _recalc(coord, _s(0)))[K]
        assert ps.closing_speed_kmh is None

    async def test_restored_values_cleared_on_seeding_fix(self):
        """First fix of each device after a restart: speed/ETA unknown, direction kept."""
        coord = _coord([A, B], resync_silence_s=0.0)
        ps = coord._pair_states[K]
        ps.direction, ps.closing_speed_kmh, ps.eta_minutes = "approaching", 40.0, 5.0
        _arrive(coord, _at(B, 0), _s(0))
        _arrive(coord, _at(A, 1000), _s(0))
        ps = (await _recalc(coord, _s(0)))[K]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("approaching", None, None)
        ps = await _fix(coord, A, 30, 750)
        assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)

    async def test_two_side_noise_lines_combine_root_sum_square(self):
        """Two movers, each noise line 2 m/s (acc 10 over 10 s): combined 2.83 m/s."""

        async def closing(step_m):
            coord = _coord([A, B], resync_silence_s=0.0)
            _arrive(coord, _at(A, 1000), _s(0))
            _arrive(coord, _at(B, 0), _s(0))
            await _recalc(coord, _s(0))
            await _fix(coord, A, 10, 1000 - step_m)
            return await _fix(coord, B, 10, step_m)

        # 1.7 m/s each: under each side's own 2 m/s line, so neither side counts.
        assert (await closing(17)).direction == "stationary"
        # 3 m/s each: both count; 6 m/s is above the root-sum-square 2.83.
        assert (await closing(30)).direction == "approaching"

    async def test_parked_partner_noisy_burst_does_not_hide_mover(self):
        """Live 2026-12-15: a parked partner's 4-fix burst (28 s, acc 20-70 m) hid the mover."""
        coord = _coord([A, B], resync_silence_s=600.0)
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 600, 3000)
        await _fix(coord, A, 720, 2700)  # 2.5 m/s closing (9 km/h)
        # B wakes after 700 s of silence: its list restarts with a jittery 28 s burst.
        for sec, d, acc in ((700, 0, 24), (708, 10, 43), (714, -15, 21), (728, 20, 69)):
            await _fix(coord, B, sec, d, acc=acc)
        ps = await _fix(coord, A, 930, 2175)  # still 2.5 m/s; B silent, burst noise ~10 km/h
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(9.0, abs=0.2)

    async def test_window_alone_used_when_clearly_moving(self):
        # Prior fix 200 s back; the window's 2 fixes show 100 m / 10 s (10 m/s, line 2).
        coord = await _pair()
        await _fix(coord, A, 0, 3000)
        await _fix(coord, A, 200, 2900)
        ps = await _fix(coord, A, 210, 2800)
        assert ps.closing_speed_kmh == pytest.approx(36.0, rel=0.01)

    async def test_window_barely_above_noise_falls_back_to_prior_fix(self):
        # Window 30 m / 10 s = 3 m/s: over its 2 m/s line but under 2x it. With the
        # prior fix the slope is ~0.13 m/s, under the 1 km/h floor: Stationary.
        coord = await _pair()
        await _fix(coord, A, 0, 3000)
        await _fix(coord, A, 200, 2990)
        ps = await _fix(coord, A, 210, 2960)
        assert ps.direction == "stationary"

    async def test_fix_after_silence_starts_window_again(self):
        """A landing: hours of silence, then a fix far away. No average over the flight."""
        coord = _coord([A, B], resync_silence_s=600.0, max_speed_kmh=1000.0)
        _arrive(coord, _at(B, 0), T0)
        await _fix(coord, A, 0, 1_000_000)
        await _fix(coord, A, 30, 1_000_000)
        ps = await _fix(coord, A, 7200, 1000)  # ~500 km/h over the 2 h gap
        assert coord._fixes[A] == [coord._fixes[A][-1]]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)
        ps = await _fix(coord, A, 7230, 750)
        assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)

    async def test_zone_event_keeps_shown_speed(self):
        """A zone occupancy update with the GPS side not reporting changes nothing shown."""
        coord = _coord([A, Z], resync_silence_s=600.0)
        coord.states[Z] = _zone()
        coord.states[A] = _at(A, 3000)  # no fix since the restart
        ps = coord._pair_states[KZ]
        ps.direction, ps.closing_speed_kmh = "stationary", 0.0  # set by the silence rule
        _arrive(coord, _zone(state="1"), _s(10))
        ps = (await _recalc(coord, _s(10)))[KZ]
        assert (ps.direction, ps.closing_speed_kmh) == ("stationary", 0.0)

    async def test_timer_tick_keeps_values(self):
        coord = await _pair()
        await _fix(coord, A, 0, 1000)
        before = await _fix(coord, A, 30, 750)
        shown = (before.direction, before.closing_speed_kmh, before.eta_minutes)
        ps = (await _recalc(coord, _s(60)))[K]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == shown


# ---------------------------------------------------------------------------
# Scanner (zone-centre) person after a restart
# ---------------------------------------------------------------------------


async def test_switch_to_zone_centre_against_a_one_fix_partner():
    coord = _coord([A, B], resync_silence_s=0.0, max_speed_kmh=1000.0)
    coord.states[Z] = _zone()
    _arrive(coord, _at(B, 0), _s(0))  # parked partner, one fix
    for sec, d in ((10, 1000), (25, 750), (40, 500)):
        ps = await _fix(coord, A, sec, d)
    assert ps.direction == "approaching" and ps.eta_minutes
    _arrive(coord, _home(A), _s(50))  # arrives home: scanner, zone centre
    ps = (await _recalc(coord, _s(50)))[K]
    assert (ps.closing_speed_kmh, ps.eta_minutes) == (None, None)


async def test_scanner_first_update_after_restart_keeps_direction():
    coord = _coord([A, B], resync_silence_s=0.0)
    coord.states[Z] = _zone()
    ps = coord._pair_states[K]
    ps.direction = "approaching"  # restored
    coord.states[A] = _at(A, 3000)  # GPS side, no fix since the restart
    _arrive(coord, _home(B), _s(0))
    ps = (await _recalc(coord, _s(0)))[K]
    assert ps.data_valid is True
    assert ps.direction == "approaching"
    assert ps.closing_speed_kmh is None


# ---------------------------------------------------------------------------
# Rule 8 per-side silence and rule 9 silence: the car approaches, then stops
# ---------------------------------------------------------------------------


async def _drive_then_stop(coord, partner_key, every_s):
    """A drives 30 km/h toward its partner for 2 min, then stops at T0+120 s."""
    dist = 2000.0
    for sec in range(0, 121, every_s):
        ps = await _fix(coord, A, sec, dist - 30 / 3.6 * sec, key=partner_key)
    assert ps.direction == "approaching"
    return dist - 1000.0


class TestCarStops:
    async def test_parked_phone_keeps_reporting_turns_stationary(self):
        coord = await _pair()
        stop = await _drive_then_stop(coord, K, 10)
        seen = {}
        for sec in range(130, 421, 10):
            seen[sec] = (await _fix(coord, A, sec, stop)).direction
        first_still = min(s for s, d in seen.items() if d == "stationary")
        assert first_still <= 240  # within the 120 s window after the stop
        assert all(d == "stationary" for s, d in seen.items() if s >= first_still)

    @pytest.mark.parametrize("silence_s", [600.0, 0.0])
    async def test_silent_car_counts_as_stopped_after_gps_silence(self, silence_s):
        coord = await _pair(resync_silence_s=silence_s)
        await _drive_then_stop(coord, K, 10)
        # Car silent from 120 s; parked partner reports every 60 s.
        dirs = {}
        for sec in range(180, 901, 60):
            _arrive(coord, _at(B, 0, acc=11), _s(sec))
            ps = (await _recalc(coord, _s(sec)))[K]
            dirs[sec] = (ps.direction, ps.closing_speed_kmh, ps.eta_minutes)
        # Its rate holds while silent under GPS silence + freeze (600 + 60 s); from then
        # on it is 0. GPS silence 0 (off): never.
        assert all(dirs[s][0] == "approaching" for s in range(180, 721, 60))
        if silence_s:
            assert dirs[780] == dirs[900] == ("stationary", 0.0, None)
        else:
            assert dirs[900][0] == "approaching"

    async def test_silent_car_vs_zone_stationary_after_silence_and_freeze(self):
        coord = _coord([A, Z], resync_silence_s=600.0)
        _arrive(coord, _zone(), _s(-3600))
        await _drive_then_stop(coord, KZ, 10)
        for sec in range(180, 661, 60):  # 1-min timer ticks, no update from anyone
            ps = (await _recalc(coord, _s(sec)))[KZ]
            assert ps.direction == "approaching", sec
        # 600 s silent at 720: the freeze arms, direction kept; Stationary once it ends.
        ps = (await _recalc(coord, _s(720)))[KZ]
        assert ps.direction == "approaching"
        assert coord._resync_holding[KZ] is True
        ps = (await _recalc(coord, _s(780)))[KZ]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)


# ---------------------------------------------------------------------------
# Rule 9: silence rule options
# ---------------------------------------------------------------------------


class TestSilenceRule:
    async def _silent_pair(self, silence_s, hold_s):
        coord = _coord([A, B], resync_silence_s=silence_s)
        coord._resync_hold_s = hold_s
        _arrive(coord, _at(B, 0), _s(0))
        await _fix(coord, A, 0, 1000)
        assert (await _fix(coord, A, 30, 750)).direction == "approaching"
        return coord

    async def test_hold_0_goes_stationary_at_silence(self):
        coord = await self._silent_pair(600.0, 0.0)
        assert (await _recalc(coord, _s(600)))[K].direction == "approaching"
        ps = (await _recalc(coord, _s(631)))[K]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)

    async def test_fix_during_freeze_keeps_its_own_clock(self):
        """Freeze ends while the fix from inside it is younger than silence + freeze: kept."""
        coord = await self._silent_pair(60.0, 180.0)
        await _recalc(coord, _s(100))  # hold arms, until 280
        assert coord._resync_holding[K] is True
        _arrive(coord, _at(A, 500), _s(110))
        _arrive(coord, _at(A, 250), _s(120))
        ps = (await _recalc(coord, _s(281)))[K]  # A quiet 161 s < 240 s
        assert coord._resync_holding[K] is False
        assert ps.direction == "approaching"

    async def test_silence_0_never_forces_stationary(self):
        coord = await self._silent_pair(0.0, 60.0)
        ps = (await _recalc(coord, _s(36_000)))[K]
        assert ps.direction == "approaching"

    async def test_update_during_hold_is_not_overridden(self):
        coord = await self._silent_pair(600.0, 60.0)
        await _recalc(coord, _s(640))  # hold arms
        assert coord._resync_holding[K] is True
        # A reports again during the hold (its window restarts after the silence).
        _arrive(coord, _at(A, 500), _s(660))
        _arrive(coord, _at(A, 250), _s(690))
        ps = (await _recalc(coord, _s(701)))[K]
        assert coord._resync_holding[K] is False
        assert ps.direction == "approaching"

    async def test_silence_spanning_restart_still_counts(self):
        """Restored direction with no update after the restart: Stationary after silence + freeze."""
        coord = _coord([A, B], resync_silence_s=600.0)
        coord._resync_hold_s = 60.0
        ps = coord._pair_states[K]
        ps.direction, ps.distance_m = "approaching", 750.0
        ps.restored_update_a = ps.restored_update_b = _s(-60)
        coord.states.update({A: _at(A, 750), B: _at(B, 0)})
        assert (await _recalc(coord, _s(60)))[K].direction == "approaching"
        await _recalc(coord, _s(540))  # 600 s since the last real update: freeze arms
        ps = (await _recalc(coord, _s(601)))[K]
        assert (ps.direction, ps.closing_speed_kmh, ps.eta_minutes) == ("stationary", 0.0, None)


# ---------------------------------------------------------------------------
# Hold: today's zone time keeps counting, a new day starts at midnight
# ---------------------------------------------------------------------------


class TestHoldZoneTime:
    def _held(self, now, prev, hold_s=600.0):
        coord = _coord([A, B], resync_silence_s=600.0)
        ps = coord._pair_states[K]
        coord.states[A], coord.states[B] = _at(A, 3000), _at(B, 0)
        coord._resync_holding[K] = True
        coord._resync_hold_until[K] = prev + timedelta(seconds=hold_s)
        ps.distance_m, ps.prev_calc_time = 3000.0, prev
        ps.today_reset_date = prev.date()
        ps.today_zone_seconds = {"mid": 100.0}
        return coord, ps

    def test_zone_time_counts_during_hold(self):
        coord, ps = self._held(_s(60), _s(0))
        coord._calc_pair(ps, A, B, _s(60), set())
        assert ps.today_zone_seconds == {"mid": 160.0}
        assert ps.today_proximity_seconds == 0.0

    def test_no_credit_after_midnight_during_hold(self):
        prev = datetime.fromisoformat("2026-12-15T23:59:30+00:00")
        coord, ps = self._held(prev + timedelta(seconds=60), prev)
        coord._calc_pair(ps, A, B, prev + timedelta(seconds=60), set())
        assert ps.today_zone_seconds == {"mid": 100.0}  # yesterday's, rolled on expiry
