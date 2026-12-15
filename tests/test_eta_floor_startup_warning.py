"""Below 1 km/h is Stationary with no ETA; 'entity not found' is only a warning once HA runs."""

from __future__ import annotations

import logging

from homeassistant.core import CoreState
import pytest

from custom_components.entity_distance.models import pair_key
from tests.test_same_position_update import A, B, _t
from tests.test_zone_nonfix_writes import _arrive, _coord, _person, _recalc


async def _approach(seconds: int):
    """B approaches A by ~111 m over `seconds`."""
    coord = _coord([A, B], resync_silence_s=0.0)
    _arrive(coord, _person(A, 51.5), _t("09:00:00"))
    _arrive(coord, _person(B, 51.600), _t("09:00:00"))
    await _recalc(coord, _t("09:00:00"))
    at = _t(f"09:{seconds // 60:02d}:{seconds % 60:02d}")
    _arrive(coord, _person(B, 51.599), at)
    return (await _recalc(coord, at))[pair_key(A, B)]


class TestEtaFloor:
    async def test_below_1_kmh_is_stationary(self):
        ps = await _approach(600)  # 111 m in 10 min = 0.67 km/h: drift, not travel
        assert ps.direction == "stationary"
        assert ps.closing_speed_kmh == 0.0
        assert ps.eta_minutes is None

    async def test_real_approach_has_eta(self):
        ps = await _approach(60)  # 111 m in 1 min: ~6.7 km/h
        assert ps.direction == "approaching"
        assert ps.closing_speed_kmh == pytest.approx(6.7, rel=0.02)
        assert ps.eta_minutes == pytest.approx(ps.distance_m / (ps.closing_speed_kmh / 3.6) / 60)


class TestEntityNotFoundLogLevel:
    @pytest.mark.parametrize(
        ("core_state", "level"),
        [(CoreState.starting, logging.DEBUG), (CoreState.running, logging.WARNING)],
    )
    async def test_level_follows_ha_state(self, caplog, core_state, level):
        coord = _coord([A, B])
        coord.hass.state = core_state
        caplog.set_level(logging.DEBUG, logger="custom_components.entity_distance")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(coord.hass.states, "get", lambda e: None if e == B else _person(A, 51.6))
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
