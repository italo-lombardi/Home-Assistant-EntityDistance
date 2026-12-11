"""Last Update survives a restart (display only); zone attribute-only writes don't count."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.util import dt as dt_util

from custom_components.entity_distance.models import pair_key
from tests import test_coordinator as tc
from tests.test_sensor import _make_last_update_sensor
from tests.test_sliding_window import T0, _coord, _count

_H = tc.TestCoordinatorLoadState()  # module import: pytest won't re-collect the class here


class TestLastUpdateRestored:
    async def test_round_trip_shown_until_live_arrival_without_touching_logic(self):
        coord, k = _H._make_coord_with_store(None)
        ps = coord._pair_states[k]
        seen = dt_util.now() - timedelta(hours=3)
        ps.last_update_a = seen
        blob = await _H._save_blob(coord, k)
        assert blob["last_update_a"] == seen.isoformat()
        assert blob["last_update_b"] is None

        coord2, k2 = _H._make_coord_with_store({f"{k[0]}__{k[1]}": blob})
        await coord2._async_load_state()
        ps2 = coord2._pair_states[k2]
        # Logic fields stay "not reported since restart" (speed/resync unchanged).
        assert ps2.last_update_a is None
        assert ps2.restored_update_a == seen
        assert ps2.restored_update_b is None
        assert _make_last_update_sensor("a", ps2).native_value == seen
        assert _make_last_update_sensor("b", ps2).native_value is None
        # A second restart with no live arrival keeps the restored value.
        assert (await _H._save_blob(coord2, k2))["last_update_a"] == seen.isoformat()
        # A live arrival wins.
        live = dt_util.now()
        ps2.last_update_a = live
        assert _make_last_update_sensor("a", ps2).native_value == live

    async def test_malformed_stamp_keeps_other_restores(self):
        for bad in ("bogus", "2026-13-45T00:00:00+00:00", "2026-01-01T00:00:00"):
            coord, k = _H._make_coord_with_store(
                {"person.alice__person.bob": {"proximity_duration_s": 7.0, "last_update_a": bad}}
            )
            await coord._async_load_state()
            ps = coord._pair_states[k]
            assert ps.proximity_duration_s == 7.0, bad
            assert ps.restored_update_a is None, bad
        # Whichever HA version: a parser that raises is swallowed too (not only None).
        from unittest.mock import patch

        from custom_components.entity_distance.coordinator import _parse_aware

        with patch(
            "custom_components.entity_distance.coordinator.dt_util.parse_datetime",
            side_effect=ValueError("month must be in 1..12"),
        ):
            assert _parse_aware("2026-13-45T00:00:00") is None


class TestZoneAttributeOnlyNotCounted:
    def _arrive(self, coord, entity_id, old, new):
        from unittest.mock import MagicMock, patch

        ev = MagicMock()
        ev.data = {
            "entity_id": entity_id,
            "old_state": MagicMock(state=old) if old is not None else None,
            "new_state": MagicMock(state=new),
        }
        coord._pending_updates.clear()
        with patch("custom_components.entity_distance.coordinator.dt_util.now", return_value=T0):
            coord._async_state_changed(ev)

    def test_zone_counts_only_state_changes(self):
        coord = _coord(entities=["person.alice", "zone.home"])
        ps = coord._pair_states[pair_key("person.alice", "zone.home")]
        side = "a" if ps.entity_a_id == "zone.home" else "b"
        for _ in range(37):  # boot: device_trackers re-added one by one
            self._arrive(coord, "zone.home", "3", "3")
        assert _count(ps, side, T0) == 0
        assert getattr(ps, f"last_update_{side}") is None  # Last Update does not move either
        assert coord._pending_updates == {"zone.home"}  # but the pair is still recalculated
        self._arrive(coord, "zone.home", "3", "2")
        self._arrive(coord, "zone.home", None, "2")
        self._arrive(coord, "zone.home", "unavailable", "2")
        assert _count(ps, side, T0) == 3
        assert getattr(ps, f"last_update_{side}") == T0

    def test_zone_on_side_a_attribute_only_ignored(self):
        coord = _coord(entities=["zone.home", "zone.work"])
        ps = coord._pair_states[pair_key("zone.home", "zone.work")]
        assert ps.entity_a_id == "zone.home"
        self._arrive(coord, "zone.home", "1", "1")
        assert ps.last_update_a is None
        assert _count(ps, "a", T0) == 0

    def test_person_attribute_only_still_counts(self):
        coord = _coord(entities=["person.alice", "zone.home"])
        ps = coord._pair_states[pair_key("person.alice", "zone.home")]
        side = "a" if ps.entity_a_id == "person.alice" else "b"
        self._arrive(coord, "person.alice", "home", "home")
        assert _count(ps, side, T0) == 1
