"""ETA is unknown below walking pace; 'entity not found' is only a warning once HA runs."""

from __future__ import annotations

import logging

from homeassistant.core import CoreState
import pytest

from custom_components.entity_distance.const import ETA_MIN_SPEED_KMH
from tests.test_same_position_update import A, B, _arrive, _coord, _pos, _recalc, _t


async def _approach(seconds: int):
    """B approaches by 100 m over `seconds` (confident move: commits on the first fix)."""
    coord = _coord(1000.0)
    p0, p1 = _pos(51.6), _pos(51.601)
    _arrive(coord, "b", _t("09:00:00"), None, p0)
    await _recalc(coord, _t("09:00:00"), 5000.0, p0)
    at = _t(f"09:{seconds // 60:02d}:{seconds % 60:02d}")
    _arrive(coord, "b", at, p0, p1)
    return await _recalc(coord, at, 4900.0, p1)


class TestEtaFloor:
    async def test_walking_pace_approach_has_no_eta(self):
        ps = await _approach(600)  # 100 m in 10 min, minus the noise budget: < 1 km/h
        assert ps.direction == "approaching"
        assert 0 < ps.closing_speed_kmh < ETA_MIN_SPEED_KMH  # speed still shown
        assert ps.eta_minutes is None

    async def test_real_approach_keeps_eta(self):
        ps = await _approach(60)  # 100 m in 1 min: ~5 km/h
        assert ps.closing_speed_kmh >= ETA_MIN_SPEED_KMH
        assert ps.eta_minutes == pytest.approx(4900 / (ps.closing_speed_kmh / 3.6) / 60)


class TestEntityNotFoundLogLevel:
    @pytest.mark.parametrize(
        ("core_state", "level"),
        [(CoreState.starting, logging.DEBUG), (CoreState.running, logging.WARNING)],
    )
    async def test_level_follows_ha_state(self, caplog, core_state, level):
        coord = _coord(1000.0)
        coord.hass.state = core_state
        caplog.set_level(logging.DEBUG, logger="custom_components.entity_distance")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(coord.hass.states, "get", lambda e: None if e == B else _pos(51.6))
            ps = coord._pair_states[next(iter(coord._pair_states))]
            from unittest.mock import patch

            with patch(
                "custom_components.entity_distance.coordinator.dt_util.now",
                return_value=_t("09:00:00"),
            ):
                await coord.async_recalculate()
        hits = [r for r in caplog.records if "entity not found" in r.getMessage()]
        assert [r.levelno for r in hits] == [level]
        assert A in hits[0].getMessage()
        assert ps.data_valid is False
