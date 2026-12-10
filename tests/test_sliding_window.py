"""Update Count / Reliable use a true sliding window (not a fixed one anchored at the first update)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from custom_components.entity_distance.models import pair_key
from tests.test_coordinator import _make_calc_pair_coordinator
from tests.test_sensor import _make_count_sensor

WINDOW_S = 1800.0
T0 = datetime(2026, 12, 10, 22, 10, 11, tzinfo=UTC)


def _coord(entities=None, min_updates=5):
    coord = _make_calc_pair_coordinator(
        entities=entities, min_updates_reliable=min_updates, updates_window_s=WINDOW_S
    )
    coord._debouncer = MagicMock()
    coord._debouncer.async_call = MagicMock(return_value=None)
    coord._pending_updates = set()
    coord._pending_fixes = set()
    coord.hass.async_create_task = MagicMock()
    coord._entity_to_pairs = {}
    for k in coord._pair_states:
        for e in k:
            coord._entity_to_pairs.setdefault(e, []).append(k)
    return coord


def _arrive(coord, entity_id, at, state="not_home"):
    ev = MagicMock()
    ev.data = {
        "entity_id": entity_id,
        "old_state": MagicMock(state="home"),
        "new_state": MagicMock(state=state),
    }
    coord._pending_updates.clear()
    with patch("custom_components.entity_distance.coordinator.dt_util.now", return_value=at):
        coord._async_state_changed(ev)


def _count(ps, which, now):
    sensor = _make_count_sensor(which, ps)
    with patch("custom_components.entity_distance.sensor.dt_util.now", return_value=now):
        return sensor.native_value


def _feed(coord, entity_id, offsets_s):
    for off in offsets_s:
        _arrive(coord, entity_id, T0 + timedelta(seconds=off))


class TestSlidingWindow:
    def test_count_does_not_reset_when_first_update_ages_out(self):
        coord = _coord()
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        # 22:10:11 then 7 more by 22:38 (8 fixes), same on both sides.
        offsets = [0, 120, 300, 600, 900, 1200, 1500, 1669]
        _feed(coord, ps.entity_a_id, offsets)
        _feed(coord, ps.entity_b_id, offsets)
        at = datetime(2026, 12, 10, 22, 40, 13, tzinfo=UTC)  # first update + 1802 s
        # The 22:10:11 fix just aged out; the other 7 are inside the window.
        assert _count(ps, "a", at) == 7
        assert _count(ps, "b", at) == 7
        assert coord.is_reliable(ps, at) is True

    def test_entries_age_out_one_by_one(self):
        coord = _coord()
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        _feed(coord, ps.entity_a_id, [0, 100, 200, 300])
        assert _count(ps, "a", T0 + timedelta(seconds=1799)) == 4
        assert _count(ps, "a", T0 + timedelta(seconds=1801)) == 3
        assert _count(ps, "a", T0 + timedelta(seconds=1901)) == 2
        assert _count(ps, "a", T0 + timedelta(seconds=2001)) == 1
        assert _count(ps, "a", T0 + timedelta(seconds=2101)) == 0

    def test_boundary_exactly_window_old_no_longer_counts(self):
        coord = _coord()
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        _feed(coord, ps.entity_a_id, [0])
        assert _count(ps, "a", T0 + timedelta(seconds=WINDOW_S - 1)) == 1
        assert _count(ps, "a", T0 + timedelta(seconds=WINDOW_S)) == 0

    def test_old_entries_pruned_on_append(self):
        coord = _coord()
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        _feed(coord, ps.entity_a_id, [0, 10, 20])
        _feed(coord, ps.entity_a_id, [4000])
        assert len(ps.updates_a) == 1  # pruned by the append itself, before any read
        assert _count(ps, "a", T0 + timedelta(seconds=4000)) == 1

    def test_unavailable_and_unknown_do_not_count(self):
        coord = _coord()
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        _arrive(coord, ps.entity_a_id, T0, state="unavailable")
        _arrive(coord, ps.entity_a_id, T0, state="unknown")
        assert _count(ps, "a", T0) == 0

    def test_sensor_decays_without_new_update(self):
        coord = _coord()
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        _feed(coord, ps.entity_a_id, [0, 600, 1200])
        assert _count(ps, "a", T0 + timedelta(seconds=1300)) == 3
        assert _count(ps, "a", T0 + timedelta(seconds=2000)) == 2
        assert _count(ps, "a", T0 + timedelta(seconds=4000)) == 0

    def test_reliable_flips_off_only_when_fewer_than_min_inside_window(self):
        coord = _coord(min_updates=3)
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        for e in (ps.entity_a_id, ps.entity_b_id):
            _feed(coord, e, [0, 900, 1000, 1100])
        assert coord.is_reliable(ps, T0 + timedelta(seconds=1700)) is True
        # t=0 ages out: 3 left, still reliable.
        assert coord.is_reliable(ps, T0 + timedelta(seconds=1801)) is True
        # t=900 ages out: 2 left < 3.
        assert coord.is_reliable(ps, T0 + timedelta(seconds=2701)) is False

    def test_zone_side_always_reliable_without_updates(self):
        coord = _coord(entities=["zone.home", "person.bob"], min_updates=3)
        ps = coord._pair_states[pair_key("zone.home", "person.bob")]
        person = "person.bob"
        _feed(coord, person, [0, 10, 20])
        assert coord.is_reliable(ps, T0 + timedelta(seconds=30)) is True
        assert coord.is_reliable(ps, T0 + timedelta(seconds=WINDOW_S + 30)) is False
