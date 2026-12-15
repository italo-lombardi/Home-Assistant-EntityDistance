"""An update repeating the previous coordinates is a normal location sample.

If the phone sends that location, that is where it is: the repeat counts as an update (Last
Update, Update Count) and goes into the fix list like any other fix, so a parked tracker that
keeps re-sending settles to Stationary.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.entity_distance.models import pair_key
from tests.test_zone_nonfix_writes import _arrive, _coord, _person, _recalc

A, B = "person.a", "person.b"
K = pair_key(A, B)


def _t(hms):
    return datetime.fromisoformat(f"2026-12-09T{hms}+00:00")


class TestRepeatIsASample:
    async def test_parked_tracker_resending_settles_to_stationary(self):
        coord = _coord([A, B], resync_silence_s=0.0)
        _arrive(coord, _person(A, 51.5), _t("09:00:00"))
        _arrive(coord, _person(B, 51.60), _t("09:00:00"))
        await _recalc(coord, _t("09:00:00"))
        _arrive(coord, _person(B, 51.61), _t("09:01:00"))
        ps = (await _recalc(coord, _t("09:01:00")))[K]
        assert ps.direction == "diverging"
        # Parked: the same position every 60 s.
        for minute in range(2, 6):
            at = _t(f"09:0{minute}:00")
            _arrive(coord, _person(B, 51.61, acc=11), at)
            ps = (await _recalc(coord, at))[K]
        assert ps.direction == "stationary"
        assert ps.closing_speed_kmh == 0.0
        assert ps.eta_minutes is None

    def test_repeat_counts_as_update_and_fix(self):
        coord = _coord([A, B], resync_silence_s=0.0)
        ps = coord._pair_states[K]
        _arrive(coord, _person(B, 51.6), _t("09:06:00"))
        _arrive(coord, _person(B, 51.6, acc=11), _t("09:07:00"))
        assert ps.last_update_b == _t("09:07:00")
        assert len(ps.updates_b) == 2
        assert [f[0] for f in coord._fixes[B]] == [_t("09:06:00"), _t("09:07:00")]
        # side a goes through the same branch
        _arrive(coord, _person(A, 51.5), _t("09:06:00"))
        _arrive(coord, _person(A, 51.5, acc=11), _t("09:08:00"))
        assert ps.last_update_a == _t("09:08:00")
        assert len(ps.updates_a) == 2
        assert len(coord._fixes[A]) == 2


class TestTwoPhones:
    async def _drive(self, with_a_heartbeat):
        """A parks (fix 06:00, maybe a same-position heartbeat at 09:00); B moves 1.1 km/30 s."""
        coord = _coord([A, B], resync_silence_s=0.0)
        _arrive(coord, _person(A, 51.5), _t("06:00:00"))
        _arrive(coord, _person(B, 51.60), _t("08:59:30"))
        await _recalc(coord, _t("08:59:30"))
        if with_a_heartbeat:
            _arrive(coord, _person(A, 51.5, acc=11), _t("09:00:00"))
        _arrive(coord, _person(B, 51.61), _t("09:00:00"))
        return (await _recalc(coord, _t("09:00:00")))[K]

    async def test_parked_phones_heartbeat_does_not_change_other_phones_speed(self):
        with_hb = await self._drive(True)
        without = await self._drive(False)
        assert without.closing_speed_kmh == pytest.approx(1112 / 30 * 3.6, rel=0.01)
        assert with_hb.closing_speed_kmh == pytest.approx(without.closing_speed_kmh, rel=0.01)
        assert with_hb.direction == without.direction == "diverging"

    async def test_window_keeps_last_120_s_plus_one_fix(self):
        coord = _coord([A, B], resync_silence_s=0.0)
        t0 = _t("09:00:00")
        for s in (0, 100, 200, 250, 300):
            _arrive(coord, _person(B, 51.6), t0 + timedelta(seconds=s))
        # 300 - 120 = 180: fixes at 200, 250, 300 plus the one just before (100).
        assert [f[0] for f in coord._fixes[B]] == [
            t0 + timedelta(seconds=s) for s in (100, 200, 250, 300)
        ]
