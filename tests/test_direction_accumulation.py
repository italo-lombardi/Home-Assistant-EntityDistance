"""Direction accumulation rework (0.5.2, "option 2").

- STATIONARY_THRESHOLD_FACTOR 0.15 -> 0.5.
- A sub-threshold fix commits stationary only once its baseline is >= STATIONARY_CONFIRM_S old
  (or on a hold expiry); otherwise the verdict is held and the baseline kept, so slow motion
  accumulates (walkers with 1-10 s fixes used to read stationary forever).
- While approaching/diverging is committed, a sub-threshold fix from the still partner is held
  while a mover's own last fix is younger than min(3 x the interval of the crossing that
  made it the mover, MOVER_HOLD_MAX_S).
- N=2 hysteresis gates only a CHANGE of direction.
- Displayed approach speed is the raw delta rate.
- direction_movers resets at the direction reset points; the first fix after a restart
  re-seeds the baseline.

Every scenario runs the real state-change listener + async_recalculate with real geodesic
distances: P moves along a meridian towards / away from Q.
"""

from __future__ import annotations

from datetime import timedelta
import random

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import State
import pytest

from custom_components.entity_distance.const import MOVER_HOLD_MAX_S, STATIONARY_CONFIRM_S
from custom_components.entity_distance.models import pair_key
from tests.test_zone_nonfix_writes import _arrive, _coord, _recalc, _t

P, Q = "person.walker", "person.home"
K = pair_key(P, Q)
_M = 1 / 111_195  # degrees of latitude per metre
Q_LAT = 51.5


def _fix(e, north_m, acc=10):
    """A GPS fix `north_m` metres north of Q's spot."""
    return State(
        e,
        "not_home",
        {"latitude": Q_LAT + north_m * _M, "longitude": -0.1, "gps_accuracy": acc},
    )


async def _step(coord, e, north_m, at, acc=10):
    _arrive(coord, _fix(e, north_m, acc), at)
    return (await _recalc(coord, at))[K]


async def _seed(north_m=1000.0, acc=10, t0=None):
    """Both devices fix at t0 (baseline seeded); returns (coord, t0)."""
    coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=0.0)
    t0 = t0 or _t("12:00:00")
    _arrive(coord, _fix(Q, 0.0, acc), t0 - timedelta(seconds=1))
    await _step(coord, P, north_m, t0, acc)
    return coord, t0


async def _drive_in(coord, t0, start_m, step_m, interval_s, n, acc=10):
    """P fixes every interval_s, step_m closer each time; returns (ps, last time, last pos)."""
    pos, at = start_m, t0
    for _ in range(n):
        pos -= step_m
        at += timedelta(seconds=interval_s)
        ps = await _step(coord, P, pos, at, acc)
    return ps, at, pos


class TestWalkerAccumulates:
    async def test_walker_with_5s_fixes_is_shown_approaching(self):
        # 1.4 m/s, a fix every 5 s: 7 m per fix, below the 20 m threshold (acc 10 x 4 x 0.5).
        coord, t0 = await _seed()
        seen = []
        pos, at = 1000.0, t0
        for _ in range(24):  # 2 minutes
            pos -= 7.0
            at += timedelta(seconds=5)
            ps = await _step(coord, P, pos, at)
            seen.append(ps.direction)
        # 3 fixes (21 m) cross the threshold: the first crossing is the N=2 candidate
        # (shown stationary), the second commits approaching and it stays committed.
        first = seen.index("approaching")
        assert first * 5 <= 30
        assert set(seen[first:]) == {"approaching"}
        assert ps.closing_speed_kmh == pytest.approx(1.4 * 3.6, rel=0.05)


class TestParkedPhones:
    async def test_parked_jitter_acc20_never_commits_a_move(self):
        # Both parked, each fix jittering along the line (sigma 10 m, acc 20 m): threshold
        # 40 m (acc 20 x 4 x 0.5). The old 15 m line committed ~17 false moves in these 2 h.
        rng = random.Random(2)
        coord, t0 = await _seed(north_m=500.0, acc=20)
        at, seen = t0, set()
        for i in range(240):  # ~2 h of 5-60 s fixes, alternating phones
            at += timedelta(seconds=rng.choice((5, 10, 15, 30, 60)))
            e, home = (P, 500.0) if i % 2 else (Q, 0.0)
            ps = await _step(coord, e, home + rng.gauss(0, 10), at, acc=20)
            seen.add(ps.direction)
        assert "approaching" not in seen
        assert "diverging" not in seen
        assert "stationary" in seen


class TestStillPartnerHold:
    async def test_partner_fix_does_not_end_approaching_within_mover_cadence(self):
        # P drives in with a fix every 60 s (100 m each); Q (still) fixes 70 s after P's last
        # fix: baseline older than STATIONARY_CONFIRM_S, but P's own motion since its last fix
        # is unseen and P is within 3 x 60 s.
        coord, t0 = await _seed(north_m=2000.0)
        ps, at, _ = await _drive_in(coord, t0, 2000.0, 100.0, 60, 3)
        assert ps.direction == "approaching"
        assert ps.direction_movers == frozenset({P})
        at += timedelta(seconds=70)
        assert STATIONARY_CONFIRM_S <= 70
        ps = await _step(coord, Q, 0.0, at)
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh > 0

    async def test_cap_releases_hold_for_sparse_mover(self):
        # P's last interval is 900 s: 3 x 900 s would hold for 45 min; the cap ends it at 180 s.
        coord, t0 = await _seed(north_m=5000.0)
        at = t0 + timedelta(seconds=900)
        ps = await _step(coord, P, 4000.0, at)  # confident 1 km move: committed at once
        assert ps.direction == "approaching"
        ps = await _step(coord, Q, 0.0, at + timedelta(seconds=100))
        assert ps.direction == "approaching"  # within the cap: held
        ps = await _step(coord, Q, 0.0, at + timedelta(seconds=MOVER_HOLD_MAX_S + 20))
        assert ps.direction == "stationary"  # cap reached: the partner's fix is believed
        assert ps.closing_speed_kmh == 0.0


class TestStopConfirm:
    async def test_stop_reads_stationary_after_confirm_window(self):
        coord, t0 = await _seed(north_m=2000.0)
        ps, at, pos = await _drive_in(coord, t0, 2000.0, 80.0, 10, 4)  # 28.8 km/h
        assert ps.direction == "approaching"
        stop = at
        for s in range(10, 60, 10):  # still reporting, same spot
            ps = await _step(coord, P, pos, stop + timedelta(seconds=s))
            assert ps.direction == "approaching", s
        ps = await _step(coord, P, pos, stop + timedelta(seconds=60))
        assert ps.direction == "stationary"


class TestHysteresisOnChangeOnly:
    async def test_reversal_gated_same_direction_not_reconfirmed(self):
        coord, t0 = await _seed(north_m=2000.0)
        at = t0 + timedelta(seconds=30)
        ps = await _step(coord, P, 1500.0, at)  # 500 m: confident, committed immediately
        assert ps.direction == "approaching"
        assert ps.direction_candidate is None
        # marginal same-direction fix (30 m: over 20 m, under the 80 m confident cutoff)
        at += timedelta(seconds=30)
        ps = await _step(coord, P, 1470.0, at)
        assert ps.direction == "approaching"
        # marginal reversal: one fix does not commit diverging
        at += timedelta(seconds=30)
        ps = await _step(coord, P, 1500.0, at)
        assert ps.direction != "diverging"
        assert (ps.direction_candidate, ps.direction_candidate_count) == ("diverging", 1)
        at += timedelta(seconds=30)
        ps = await _step(coord, P, 1530.0, at)
        assert ps.direction == "diverging"


class TestRawSpeed:
    async def test_30kmh_drive_reads_30(self):
        # 83.3 m per 10 s; acc 20 -> budget 80 m: minus the budget this read ~1 km/h.
        coord, t0 = await _seed(north_m=3000.0, acc=20)
        ps, _, _ = await _drive_in(coord, t0, 3000.0, 250 / 30 * 10, 10, 4, acc=20)
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(30.0, rel=0.02)


class TestMoversReset:
    async def test_teleport_rejection_clears_movers(self):
        coord, t0 = await _seed(north_m=2000.0)
        ps, at, _ = await _drive_in(coord, t0, 2000.0, 100.0, 30, 2)
        assert ps.direction_movers == frozenset({P})
        ps = await _step(coord, P, 100_000.0, at + timedelta(seconds=30))  # ~12,000 km/h
        assert ps.direction is None
        assert ps.direction_movers == frozenset()

    async def test_invalid_past_grace_clears_movers(self):
        coord, t0 = await _seed(north_m=2000.0)
        ps, at, _ = await _drive_in(coord, t0, 2000.0, 100.0, 30, 2)
        assert ps.direction_movers == frozenset({P})
        _arrive(coord, State(P, STATE_UNAVAILABLE), at + timedelta(seconds=30))
        ps = (await _recalc(coord, at + timedelta(seconds=30)))[K]
        assert ps.direction_movers == frozenset({P})  # in grace: streak preserved (F3)
        later = at + timedelta(seconds=30 + coord._grace_window_s + 60)
        ps = (await _recalc(coord, later))[K]
        assert not ps.data_valid
        assert ps.direction_movers == frozenset()


class TestRestartReseed:
    async def test_first_fix_after_restart_reseeds_baseline(self):
        boot = _t("08:00:00")
        coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=0.0)
        coord._listen_since = boot
        coord.states[P] = _fix(P, 1000.0)  # restored states, no fix since boot
        coord.states[Q] = _fix(Q, 0.0)
        await _recalc(coord, boot + timedelta(seconds=5))
        ps = await _step(coord, Q, 0.0, boot + timedelta(seconds=10))  # Q seeds the baseline
        assert ps.last_fix_distance_m == pytest.approx(1000.0, abs=1.0)
        # P's first fix: moved 18 m during an unknown silence (sub-threshold, 30 s window)
        ps = await _step(coord, P, 982.0, boot + timedelta(seconds=30))
        assert ps.closing_speed_kmh is None
        assert ps.last_fix_time == boot + timedelta(seconds=30)
        assert ps.last_fix_distance_m == pytest.approx(982.0, abs=1.0)
        # next 5 m is measured from 982 m, not 1000 m (23 m would cross the 20 m threshold)
        ps = await _step(coord, P, 977.0, boot + timedelta(seconds=40))
        assert ps.direction_candidate is None
        assert ps.direction is None
        assert ps.last_fix_distance_m == pytest.approx(982.0, abs=1.0)  # held, accumulating


async def _replay(coord, t0, events):
    """Replay (seconds after t0, entity, north_m, acc) fixes in time order; yields (t, ps)."""
    for t, e, n, acc in sorted(events):
        yield t, await _step(coord, e, n, t0 + timedelta(seconds=t), acc)


class TestSparseMoverCandidateHold:
    async def test_still_partner_fix_does_not_wipe_pending_candidate(self):
        # Walker (1.4 m/s, a fix every 60 s: 84 m, acc 20) vs a still partner fixing every
        # 10 s. Threshold 40 m, confident cutoff 160 m: each walker fix is a marginal N=2
        # candidate. The partner fix 57 s later (baseline past STATIONARY_CONFIRM_S) used to
        # commit stationary, clearing the candidate, so the walker never got past it.
        coord, t0 = await _seed(north_m=1000.0, acc=20)
        events = [(60 * i, P, 1000.0 - 84.0 * i, 20) for i in range(1, 11)]
        events += [(7 + 10 * i, Q, float(i % 2), 20) for i in range(60)]
        seen = [(t, ps.direction) async for t, ps in _replay(coord, t0, events)]
        assert {d for t, d in seen if t >= 120} == {"approaching"}
        assert coord._pair_states[K].closing_speed_kmh == pytest.approx(1.4 * 3.6, rel=0.05)


class TestFixBurst:
    @pytest.mark.parametrize("acc", [10, 15])
    async def test_sparse_car_with_fix_bursts_keeps_its_hold_and_speed(self, acc):
        # A car (50 km/h) fixes every 120 s as a 1.5 s pair; a still partner fixes every 10 s.
        # The burst's second fix is skipped by the sub-5 s floor, so (acc 10) the partner's
        # next fix carried the car's 1.5 s of motion and was credited with it over its own
        # 10 s: 8 km/h, ETA 121 min; and (acc 15) the 1.5 s gap capped the car's hold at
        # 4.5 s, so the partner's fixes committed stationary between bursts.
        v = 50 / 3.6
        coord, t0 = await _seed(north_m=20_000.0, acc=acc)
        events = [(t, P, 20_000.0 - v * t, acc) for s in (120, 240, 360) for t in (s, s + 1.5)]
        events += [(t, Q, ((t * 7) % 11) * 0.5 - 2.5, 10) for t in range(3, 480, 10)]
        async for t, ps in _replay(coord, t0, events):
            if t >= 120:
                assert ps.direction == "approaching", t
                assert ps.closing_speed_kmh == pytest.approx(50.0, rel=0.05), t


class TestSlowSparseLowAccuracy:
    async def test_walker_at_acc50_with_60s_fixes_accumulates(self):
        # 84 m per 60 s fix vs a 100 m threshold (acc 50): a sub-threshold delta above half
        # the threshold is held, not committed stationary, so the next fix crosses (168 m).
        coord, t0 = await _seed(north_m=1000.0, acc=50)
        events = [(60 * i, P, 1000.0 - 84.0 * i, 50) for i in range(1, 11)]
        seen = [(t, ps.direction) async for t, ps in _replay(coord, t0, events)]
        assert {d for t, d in seen if t >= 240} == {"approaching"}
        assert seen[1] == (120, "stationary")  # first crossing: the N=2 candidate
        assert coord._pair_states[K].direction_candidate is None

    async def test_parked_jitter_below_half_threshold_commits_stationary(self):
        coord, t0 = await _seed(north_m=1000.0, acc=50)
        ps = await _step(coord, P, 1060.0, t0 + timedelta(seconds=60), acc=50)
        assert ps.direction is None  # 60 m: below 100 m, above 50 m -> held
        ps = await _step(coord, P, 1030.0, t0 + timedelta(seconds=120), acc=50)
        assert ps.direction == "stationary"  # 30 m over 120 s: below half the threshold

    async def test_3kmh_walker_at_acc65_with_60s_fixes_stays_approaching(self):
        # Parks the car (30 km/h, committed approaching), then walks on at 3 km/h: 50 m per
        # 60 s fix vs a 130 m threshold (acc 65), above the walking floor but below half the
        # threshold. A delta in the committed direction within 3 of the walker's own fix
        # intervals keeps accumulating instead of committing stationary on every fix.
        coord, t0 = await _seed(north_m=3000.0, acc=65)
        ps, at, pos = await _drive_in(coord, t0, 3000.0, 250.0, 30, 4, acc=65)
        assert ps.direction == "approaching"
        events = [(60 * i, P, pos - 50.0 * i, 65) for i in range(1, 16)]
        seen = [(ps.direction, ps.closing_speed_kmh) async for _, ps in _replay(coord, at, events)]
        assert {d for d, _ in seen} == {"approaching"}
        assert all(v == pytest.approx(3.0, rel=0.05) for _, v in seen[2:])

    async def test_parked_noise_after_arrival_shows_no_eta(self):
        # Arrives (30 km/h, 30 s fixes, acc 65), then parks: noise creeping towards the
        # partner (same sign as the committed direction) for 4 min, then 1 h of random
        # jitter. The same-sign rule above needs the walker's own cadence: without that
        # bound the creep held Approaching with the 30 km/h ETA for 3.5 min.
        rng = random.Random(4)
        coord, t0 = await _seed(north_m=1300.0, acc=65)
        ps, at, pos = await _drive_in(coord, t0, 1300.0, 250.0, 30, 4, acc=65)
        assert ps.eta_minutes is not None
        creep = [-30, -45, -50, -60, -55, -60, -60, -60]
        events = [(30 * i, P, pos + o, 65) for i, o in enumerate(creep, 1)]
        events += [(240 + 30 * i, P, pos + rng.gauss(0, 20), 65) for i in range(1, 121)]
        seen = [(t, ps.direction, ps.eta_minutes) async for t, ps in _replay(coord, at, events)]
        assert [t for t, _, eta in seen if eta is not None and t > 60] == []
        assert {d for t, d, _ in seen if t > 60} == {"stationary"}


class TestRestoredDirectionNeedsConfirmation:
    async def test_marginal_fix_after_restart_does_not_confirm_restored_direction(self):
        # Direction restored from storage; who moved is unknown (direction_movers empty).
        # A single 25 m fix (threshold 16 m, confident 64 m) used to commit approaching
        # 1.5 km/h for a parked device; now it is only the N=2 candidate.
        coord, t0 = await _seed(north_m=1000.0, acc=8)
        ps = coord._pair_states[K]
        ps.direction, ps.closing_speed_kmh = "approaching", 30.0
        assert ps.direction_movers == frozenset()
        ps = await _step(coord, P, 975.0, t0 + timedelta(seconds=60), acc=8)
        assert ps.direction == "stationary"
        assert (ps.direction_candidate, ps.direction_candidate_count) == ("approaching", 1)
        ps = await _step(coord, P, 950.0, t0 + timedelta(seconds=120), acc=8)
        assert ps.direction == "approaching"  # second agreeing fix confirms


class TestRuleTeeth:
    """One scenario per rule; each fails when its rule is removed."""

    async def test_burst_hold_ends_at_max_age(self):
        # P drives in (50 km/h), its last fix a 1.5 s burst (skipped by the sub-5 s floor),
        # then goes silent. Q's own real drive away is held as P's unconsumed burst, but only
        # until P's burst is MOVER_HOLD_MAX_S old: then Q's move commits diverging.
        coord, t0 = await _seed(north_m=5000.0)
        v = 50 / 3.6
        for s in (60, 120, 121.5):
            ps = await _step(coord, P, 5000 - v * s, t0 + timedelta(seconds=s))
        assert ps.direction == "approaching"
        burst = t0 + timedelta(seconds=121.5)
        seen = []
        for i in range(1, 31):  # Q drives south (away) at 30 km/h, a fix every 10 s
            ps = await _step(coord, Q, -83.0 * i, burst + timedelta(seconds=10 * i))
            seen.append((10 * i, ps.direction))
        first = next(t for t, d in seen if d == "diverging")
        assert MOVER_HOLD_MAX_S <= first <= MOVER_HOLD_MAX_S + 20
        assert {d for t, d in seen if t < MOVER_HOLD_MAX_S} == {"approaching"}
        assert {d for t, d in seen if t >= first} == {"diverging"}

    async def test_mover_own_rapid_fixes_still_cross(self):
        # A 3 s tracker: every 2nd fix is evaluated (6 s window) while its previous fix is
        # only 3 s old. Its own crossings must commit, so a U-turn reads diverging.
        coord, t0 = await _seed(north_m=2000.0)
        v = 50 / 3.6
        pos, at = 2000.0, t0
        for _ in range(20):  # 60 s in
            pos -= 3 * v
            at += timedelta(seconds=3)
            ps = await _step(coord, P, pos, at)
        assert ps.direction == "approaching"
        assert ps.direction_movers == frozenset({P})
        for _ in range(10):  # U-turn: 30 s out
            pos += 3 * v
            at += timedelta(seconds=3)
            ps = await _step(coord, P, pos, at)
        assert ps.direction == "diverging"
        assert ps.closing_speed_kmh == pytest.approx(50.0, rel=0.05)

    async def test_frequent_mover_hold_lasts_three_windows_not_max(self):
        # A 2 s tracker (6 s evaluated windows) parks and goes silent; Q (still) fixes every
        # 10 s. The hold is 3 x 6 s, so stationary comes once the baseline is
        # STATIONARY_CONFIRM_S old, not after MOVER_HOLD_MAX_S.
        coord, t0 = await _seed(north_m=2000.0)
        v = 50 / 3.6
        pos, at = 2000.0, t0
        for _ in range(30):
            pos -= 2 * v
            at += timedelta(seconds=2)
            ps = await _step(coord, P, pos, at)
        assert ps.direction == "approaching"
        assert ps.direction_mover_window_s == pytest.approx(6.0)
        stop, seen = at, []
        for i in range(1, 19):
            ps = await _step(coord, Q, 0.0, stop + timedelta(seconds=10 * i))
            seen.append((10 * i, ps.direction))
        first = next(t for t, d in seen if d == "stationary")
        assert first <= STATIONARY_CONFIRM_S + 10 < MOVER_HOLD_MAX_S
        assert ps.closing_speed_kmh == 0.0

    async def test_fast_tracker_parks_silent_vs_sparse_partner_not_held_as_burst(self):
        # A 2 s tracker's last fix is F5-skipped (not yet in the baseline), then it parks
        # and goes silent; Q (still) fixes every 30 s. Its normal cadence is not a sparse
        # mover's burst: stationary within ~1-2 min, not after MOVER_HOLD_MAX_S (was ~4 min).
        coord, t0 = await _seed(north_m=2000.0)
        v = 50 / 3.6
        pos, at = 2000.0, t0
        for _ in range(31):
            pos -= 2 * v
            at += timedelta(seconds=2)
            ps = await _step(coord, P, pos, at)
        assert ps.direction == "approaching"
        stop, seen = at, []
        for i in range(1, 9):
            ps = await _step(coord, Q, 0.0, stop + timedelta(seconds=30 * i))
            seen.append((30 * i, ps.direction))
        first = next(t for t, d in seen if d == "stationary")
        assert first <= 2 * STATIONARY_CONFIRM_S < MOVER_HOLD_MAX_S

    async def test_drift_below_walking_pace_reads_stationary(self):
        # acc 10: threshold 20 m, half 10 m. 15 m in 120 s (0.45 km/h) is above half the
        # threshold but below the walking floor (15 m per 54 s): stationary, not held.
        coord, t0 = await _seed(north_m=2000.0)
        ps, at, pos = await _drive_in(coord, t0, 2000.0, 100.0, 10, 3)
        assert ps.direction == "approaching"
        ps = await _step(coord, P, pos - 15.0, at + timedelta(seconds=120))
        assert ps.direction == "stationary"

    async def test_hold_expiry_commits_stationary_on_young_baseline(self):
        # A sub-threshold fix 10 s after the baseline is normally held (too young); on a
        # resync hold expiry it commits stationary at once.
        for expired in (False, True):
            coord, t0 = await _seed(north_m=2000.0)
            ps, at, pos = await _drive_in(coord, t0, 2000.0, 100.0, 10, 3)
            assert ps.direction == "approaching"
            at += timedelta(seconds=10)
            if expired:
                coord._resync_holding[K] = True
                coord._resync_hold_until[K] = at
            ps = await _step(coord, P, pos - 5.0, at)
            assert ps.direction == ("stationary" if expired else "approaching")


@pytest.mark.parametrize(("vq", "max_speed"), [(3.0, 0.0), (14.0, 100.0)])
async def test_held_sparse_fix_not_timed_by_other_sides_span(vq, max_speed):
    # acc 50 (threshold 100 m): walker P fixes ~every 65 s and is held under the threshold;
    # Q moves and fixes every 5 s. Q's next fix carried P's held 99 m in the delta and
    # divided it by Q's 5 s: 82 km/h for a true 16, and with Max speed 100 a false
    # teleport (direction unknown, baseline reset). P's held move uses P's own interval.
    from tests.test_zone_nonfix_writes import _t

    coord = _coord([P, Q], resync_silence_s=0.0, max_speed_kmh=max_speed)
    t0 = _t("12:00:00")
    true_kmh = (1.4 + vq) * 3.6
    start = 20000.0

    def pos(e, s):
        return start - 1.4 * s if e == P else vq * s

    ev = [(s, Q) for s in range(5, 401, 5)]
    ev += [(s, P) for s in (0.0, 60.0, 130.0, 200.0, 270.0, 322.2, 393.2)]
    _arrive(coord, _fix(Q, 0.0, 50), t0 - timedelta(seconds=1))
    rows = []
    for s, e in sorted(ev):
        _arrive(coord, _fix(e, pos(e, s), 50), t0 + timedelta(seconds=s))
        ps = (await _recalc(coord, t0 + timedelta(seconds=s)))[K]
        rows.append((s, ps.direction, ps.closing_speed_kmh))
    late = [r for r in rows if r[0] >= 120]
    assert all(d is not None for _, d, _ in late), late
    assert max(sp or 0 for *_, sp in late) <= true_kmh * 1.05, late
