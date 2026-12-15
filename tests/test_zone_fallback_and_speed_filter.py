"""Tests for zone-coordinate fallback (HA 2026.7) and accuracy-adjusted speed filter."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State
import pytest

from custom_components.entity_distance.coordinator import (
    _find_zone_by_name,
    _resolve_coords,
)
from custom_components.entity_distance.models import pair_key
from tests.conftest import make_state, make_zone_state

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_hass(zone_states: list[State] | None = None, extra: dict[str, State] | None = None):
    """Return a minimal hass mock with a state machine."""
    hass = MagicMock()
    zone_states = zone_states or []
    extra = extra or {}

    state_map: dict[str, State] = {s.entity_id: s for s in zone_states}
    state_map.update(extra)

    hass.states.get.side_effect = lambda eid: state_map.get(eid)
    hass.states.async_all.side_effect = lambda domain: [
        s for s in state_map.values() if s.entity_id.startswith(f"{domain}.")
    ]
    return hass


def _make_coord_coordinator(
    entities=None,
    entry_threshold_m=500.0,
    exit_threshold_m=500.0,
    max_accuracy_m=0.0,
    max_speed_kmh=0.0,
    resync_silence_s=0.0,
    resync_hold_s=60.0,
    require_reliable=False,
    min_updates_reliable=1,
    updates_window_s=1800.0,
    hass=None,
):
    import itertools

    from custom_components.entity_distance.const import (
        BUCKET_FAR,
        BUCKET_MID,
        BUCKET_NEAR,
        BUCKET_VERY_NEAR,
        DEFAULT_ZONE_FAR_M,
        DEFAULT_ZONE_MID_M,
        DEFAULT_ZONE_NEAR_M,
        DEFAULT_ZONE_VERY_NEAR_M,
    )
    from custom_components.entity_distance.coordinator import EntityDistanceCoordinator

    if entities is None:
        entities = ["person.alice", "person.bob"]

    coord = EntityDistanceCoordinator.__new__(EntityDistanceCoordinator)
    coord._fixes = {}
    coord._rejected = {}
    coord._resumed = set()
    coord._silent = set()
    coord._restored = {}
    coord._saved_fixes = {}
    coord._entities = entities
    coord._entry_threshold_m = entry_threshold_m
    coord._exit_threshold_m = exit_threshold_m
    coord._max_accuracy_m = max_accuracy_m
    coord._max_speed_kmh = max_speed_kmh
    coord._resync_silence_s = resync_silence_s
    coord._resync_hold_s = resync_hold_s
    coord._debounce_s = 0.0
    coord._grace_window_s = 900.0
    coord._require_reliable = require_reliable
    coord._min_updates_reliable = min_updates_reliable
    coord._updates_window_s = updates_window_s
    coord._bucket_thresholds = {
        BUCKET_VERY_NEAR: DEFAULT_ZONE_VERY_NEAR_M,
        BUCKET_NEAR: DEFAULT_ZONE_NEAR_M,
        BUCKET_MID: DEFAULT_ZONE_MID_M,
        BUCKET_FAR: DEFAULT_ZONE_FAR_M,
    }

    pairs = {}
    resync_holding = {}
    resync_hold_until = {}
    for a, b in itertools.combinations(entities, 2):
        k = pair_key(a, b)
        from custom_components.entity_distance.models import PairState

        pairs[k] = PairState(entity_a_id=k[0], entity_b_id=k[1])
        resync_holding[k] = False
        resync_hold_until[k] = None

    coord._pair_states = pairs
    coord._resync_holding = resync_holding
    coord._resync_hold_until = resync_hold_until
    coord._altitude_aligned_threshold_m = 5.0
    coord._max_vertical_accuracy_m = 0.0
    coord.hass = hass or MagicMock()
    return coord


# ---------------------------------------------------------------------------
# _find_zone_by_name
# ---------------------------------------------------------------------------


class TestFindZoneByName:
    def test_fast_path_direct_object_id(self):
        zone = make_zone_state("zone.home", 51.5, -0.1)
        hass = _make_hass([zone])
        result = _find_zone_by_name(hass, "home")
        assert result is zone

    def test_fast_path_slugified_name(self):
        zone = make_zone_state("zone.my_work", 51.6, -0.2)
        hass = _make_hass([zone])
        result = _find_zone_by_name(hass, "My Work")
        assert result is zone

    def test_slow_path_state_name_match(self):
        # Zone with object_id "office" but State.name "The Office"
        zone = State(
            "zone.office",
            "0",
            {
                "latitude": 51.5,
                "longitude": -0.1,
                "radius": 50,
                "friendly_name": "The Office",
            },
        )
        hass = _make_hass([zone])
        result = _find_zone_by_name(hass, "The Office")
        assert result is zone

    def test_slow_path_case_insensitive(self):
        zone = State(
            "zone.work",
            "0",
            {
                "latitude": 51.5,
                "longitude": -0.1,
                "radius": 50,
                "friendly_name": "Work",
            },
        )
        hass = _make_hass([zone])
        result = _find_zone_by_name(hass, "work")
        assert result is zone

    def test_no_match_returns_none(self):
        zone = make_zone_state("zone.home", 51.5, -0.1)
        hass = _make_hass([zone])
        result = _find_zone_by_name(hass, "nowhere")
        assert result is None

    def test_empty_name_returns_none(self):
        hass = _make_hass([])
        result = _find_zone_by_name(hass, "")
        assert result is None

    def test_no_zones_returns_none(self):
        hass = _make_hass([])
        result = _find_zone_by_name(hass, "home")
        assert result is None


# ---------------------------------------------------------------------------
# _resolve_coords
# ---------------------------------------------------------------------------


class TestResolveCoords:
    def test_gps_coords_returned_as_is(self):
        state = make_state("person.alice", 51.5, -0.1, accuracy=20)
        hass = _make_hass()
        result, fallback = _resolve_coords(state, hass)
        assert result == (51.5, -0.1, 20)
        assert fallback is False

    def test_zone_entity_no_fallback(self):
        zone = make_zone_state("zone.home", 51.5, -0.1)
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(zone, hass)
        # zone.home has lat/lon → _get_coords succeeds, no fallback needed
        assert result is not None
        assert fallback is False

    def test_zone_entity_no_coords_returns_none_not_fallback(self):
        # Zone entity with no lat/lon (misconfigured) — must return None, False
        # not attempt a recursive zone fallback.
        zone = State("zone.broken", "0", {})
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(zone, hass)
        assert result is None
        assert fallback is False

    def test_not_home_state_returns_none(self):
        state = State("person.alice", "not_home", {})
        hass = _make_hass()
        result, fallback = _resolve_coords(state, hass)
        assert result is None
        assert fallback is False

    def test_unavailable_state_returns_none(self):
        state = State("person.alice", STATE_UNAVAILABLE, {})
        hass = _make_hass()
        result, fallback = _resolve_coords(state, hass)
        assert result is None
        assert fallback is False

    def test_unknown_state_returns_none(self):
        state = State("person.alice", STATE_UNKNOWN, {})
        hass = _make_hass()
        result, fallback = _resolve_coords(state, hass)
        assert result is None
        assert fallback is False

    def test_home_state_no_gps_uses_zone_fallback(self):
        state = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(state, hass)
        assert fallback is True
        assert result == (51.5, -0.1, 100.0)

    def test_named_zone_state_no_gps_uses_zone_fallback(self):
        state = State("person.alice", "work", {})
        zone = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(state, hass)
        assert fallback is True
        assert result == (51.6, -0.2, 50.0)

    def test_zone_not_found_returns_none(self):
        state = State("person.alice", "home", {})
        hass = _make_hass([])  # no zones
        result, fallback = _resolve_coords(state, hass)
        assert result is None
        assert fallback is False

    def test_zone_fallback_missing_radius_returns_none_accuracy(self):
        state = State("person.alice", "home", {})
        zone = State("zone.home", "0", {"latitude": 51.5, "longitude": -0.1})  # no radius
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(state, hass)
        assert fallback is True
        assert result is not None
        lat, lon, acc = result
        assert acc is None

    def test_gps_coords_take_priority_over_zone_fallback(self):
        # person has both GPS coords AND state="home" — GPS must win
        state = make_state("person.alice", 51.5, -0.1, accuracy=10)
        # state is "home" from make_state default
        zone = make_zone_state("zone.home", 99.0, 99.0, radius=100)
        hass = _make_hass([zone])
        result, fallback = _resolve_coords(state, hass)
        assert fallback is False
        assert result[0] == 51.5  # GPS lat, not zone lat


# ---------------------------------------------------------------------------
# Zone fallback in _calc_pair — is_zone extension and filter skips
# ---------------------------------------------------------------------------


class TestCalcPairZoneFallback:
    """_calc_pair with zone-fallback entity: accuracy/speed/direction guards correct."""

    def _calc_pair_with_zone(
        self,
        person_state,
        zone,
        other_state,
        max_speed_kmh=1000.0,
        max_accuracy_m=150.0,
        prev_dist=None,
        prev_calc_offset_s=None,
    ):
        hass = _make_hass(
            zone_states=[zone],
            extra={
                person_state.entity_id: person_state,
                other_state.entity_id: other_state,
            },
        )
        coord = _make_coord_coordinator(
            entities=[person_state.entity_id, other_state.entity_id],
            max_speed_kmh=max_speed_kmh,
            max_accuracy_m=max_accuracy_m,
            hass=hass,
        )
        k = pair_key(person_state.entity_id, other_state.entity_id)
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        if prev_dist is not None:
            ps.prev_distance_m = prev_dist
            ps.prev_calc_time = now - timedelta(seconds=prev_calc_offset_s or 60)
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=5.0,
        ):
            result = coord._calc_pair(ps, person_state.entity_id, other_state.entity_id, now, set())
        return result

    def test_zone_fallback_accuracy_filter_skipped(self):
        # Person at home via scanner. Zone radius=200m > max_accuracy_m=150m.
        # Without the fix: accuracy filter would reject acc=200m.
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=200)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(person, zone, other, max_accuracy_m=150.0)
        assert result.data_valid is True
        assert result.last_error != "accuracy_filter_a"

    def test_zone_fallback_nulls_prev_distance_m(self):
        # After zone fallback tick, ps.prev_distance_m must be None so
        # the next GPS tick doesn't compare against the zone centroid.
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(person, zone, other)
        assert result.prev_distance_m is None

    def test_zone_fallback_does_not_store_radius_as_accuracy(self):
        # ps.accuracy_a must be None after a zone-fallback tick so stale
        # zone radius doesn't inflate noise_budget_m on the next GPS tick.
        # Use radius=200 so the pre-nulling value (200) is distinguishable
        # from an entity that never had accuracy (None).
        # Also assert accuracy_b is preserved — the null must be one-sided.
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=200)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(person, zone, other)
        assert result.accuracy_a is None  # zone-fallback side: nulled
        assert result.accuracy_b == 10.0  # GPS side: preserved

    def test_zone_fallback_direction_not_computed(self):
        # Direction must be None when zone fallback active (no reliable baseline).
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(
            person,
            zone,
            other,
            prev_dist=500.0,
            prev_calc_offset_s=60,
        )
        assert result.direction is None
        assert result.closing_speed_kmh is None

    def test_zone_fallback_data_valid(self):
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(person, zone, other)
        assert result.data_valid is True

    def test_gps_entity_unaffected_by_zone_fallback_changes(self):
        # Entity with GPS coords: zone_fallback=False, behavior identical to before.
        person = make_state("person.alice", 51.5, -0.1, accuracy=20)
        other = make_state("person.bob", 51.6, -0.2, accuracy=20)
        hass = _make_hass(extra={person.entity_id: person, other.entity_id: other})
        coord = _make_coord_coordinator(
            entities=["person.alice", "person.bob"],
            max_accuracy_m=0.0,
            max_speed_kmh=0.0,
            hass=hass,
        )
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=200.0,
        ):
            result = coord._calc_pair(ps, "person.alice", "person.bob", now, set())
        assert result.data_valid is True
        assert result.accuracy_a == 20.0  # GPS accuracy preserved

    def test_require_reliable_skips_zone_fallback_pair(self):
        # require_reliable=True must NOT block proximity for zone-fallback pairs.
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        hass = _make_hass(
            zone_states=[zone],
            extra={person.entity_id: person, other.entity_id: other},
        )
        coord = _make_coord_coordinator(
            entities=["person.alice", "person.bob"],
            require_reliable=True,
            min_updates_reliable=10,  # unreachable without many GPS updates
            entry_threshold_m=100.0,
            hass=hass,
        )
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=5.0,
        ):
            result = coord._calc_pair(ps, "person.alice", "person.bob", now, set())
        assert result.proximity is True

    def test_both_entities_home_via_scanner_distance_zero(self):
        # Two people both at home via scanner → both use zone.home coords → dist≈0.
        person_a = State("person.alice", "home", {})
        person_b = State("person.bob", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        hass = _make_hass(
            zone_states=[zone],
            extra={person_a.entity_id: person_a, person_b.entity_id: person_b},
        )
        coord = _make_coord_coordinator(
            entities=["person.alice", "person.bob"],
            entry_threshold_m=200.0,
            hass=hass,
        )
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        # ha_distance with identical coords = 0
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=0.0,
        ):
            result = coord._calc_pair(ps, "person.alice", "person.bob", now, set())
        assert result.data_valid is True
        assert result.proximity is True


# ---------------------------------------------------------------------------
# Resync silence with zone fallback — per-side staleness
# ---------------------------------------------------------------------------


class TestResyncSilenceZoneFallback:
    """Resync silence must use _is_zone() directly, not the composite flag."""

    def test_stale_gps_partner_triggers_resync_when_one_entity_is_zone_fallback(self):
        # person.alice is home via scanner (zone fallback), person.bob is GPS
        # but silent for > resync_silence_s. Resync must still fire.
        person_a = State("person.alice", "home", {})
        person_b = make_state("person.bob", 51.6, -0.2, accuracy=20)
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        hass = _make_hass(
            zone_states=[zone],
            extra={person_a.entity_id: person_a, person_b.entity_id: person_b},
        )
        coord = _make_coord_coordinator(
            entities=["person.alice", "person.bob"],
            resync_silence_s=600.0,
            resync_hold_s=60.0,
            hass=hass,
        )
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        # Both last_update times stale (> 600s ago)
        ps.last_update_a = now - timedelta(seconds=700)
        ps.last_update_b = now - timedelta(seconds=700)

        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100.0,
        ):
            coord._calc_pair(ps, "person.alice", "person.bob", now, set())

        assert coord._resync_holding[k] is True

    def test_hold_does_not_reseed_baseline_with_zone_centroid_distance(self):
        # K15: alice is home via scanner (zone fallback) -> her "position" is the zone
        # centroid. The hold branch must not re-seed prev_distance_m with that distance.
        person_a = State("person.alice", "home", {})
        person_b = make_state("person.bob", 51.6, -0.2, accuracy=20)
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        hass = _make_hass(
            zone_states=[zone],
            extra={person_a.entity_id: person_a, person_b.entity_id: person_b},
        )
        coord = _make_coord_coordinator(
            entities=["person.alice", "person.bob"],
            resync_silence_s=600.0,
            resync_hold_s=60.0,
            hass=hass,
        )
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.last_update_a = now - timedelta(seconds=700)
        ps.last_update_b = now - timedelta(seconds=700)

        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100.0,
        ):
            coord._calc_pair(ps, "person.alice", "person.bob", now, set())

        assert coord._resync_holding[k] is True
        assert ps.prev_distance_m is None

    def test_true_zone_entity_still_skips_resync(self):
        # zone.home as entity_b (real zone entity) — resync must not fire
        # when the person side (alice) is fresh.
        person_a = make_state("person.alice", 51.5, -0.1, accuracy=20)
        zone_b = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        hass = _make_hass(
            zone_states=[zone_b],
            extra={person_a.entity_id: person_a, zone_b.entity_id: zone_b},
        )
        coord = _make_coord_coordinator(
            entities=["person.alice", "zone.home"],
            resync_silence_s=600.0,
            resync_hold_s=60.0,
            hass=hass,
        )
        k = pair_key("person.alice", "zone.home")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        # alice is fresh (10s ago), zone has no last_update (never emits state_changed)
        ps.last_update_a = now - timedelta(seconds=10)
        ps.last_update_b = None  # zone entity never updates via state_changed

        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100.0,
        ):
            coord._calc_pair(ps, "person.alice", "zone.home", now, set())

        assert coord._resync_holding[k] is False


# ---------------------------------------------------------------------------
# Zone-zone pairs
# ---------------------------------------------------------------------------


class TestZoneZonePair:
    """Two real zone entities as a pair — fixed points, no GPS noise, no state changes."""

    def _make_zone_zone_coord(self, zone_a, zone_b, prev_dist=None, prev_offset_s=None):
        hass = _make_hass(
            zone_states=[zone_a, zone_b],
            extra={zone_a.entity_id: zone_a, zone_b.entity_id: zone_b},
        )
        coord = _make_coord_coordinator(
            entities=[zone_a.entity_id, zone_b.entity_id],
            max_speed_kmh=150.0,
            resync_silence_s=600.0,
            hass=hass,
        )
        k = pair_key(zone_a.entity_id, zone_b.entity_id)
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        if prev_dist is not None:
            ps.prev_distance_m = prev_dist
            ps.prev_calc_time = now - timedelta(seconds=prev_offset_s or 60)
        return coord, k, ps, now

    def test_zone_zone_data_valid(self):
        zone_a = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        zone_b = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        coord, k, ps, now = self._make_zone_zone_coord(zone_a, zone_b)
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=10000.0,
        ):
            result = coord._calc_pair(ps, zone_a.entity_id, zone_b.entity_id, now, set())
        assert result.data_valid is True

    def test_zone_zone_direction_stationary_on_first_tick(self):
        # Both sides zone-based → genuinely stationary relative to each other, even
        # with no prior baseline. Reports "stationary" instead of leaving it unknown.
        zone_a = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        zone_b = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        coord, k, ps, now = self._make_zone_zone_coord(zone_a, zone_b)
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=10000.0,
        ):
            result = coord._calc_pair(ps, zone_a.entity_id, zone_b.entity_id, now, set())
        assert result.direction == "stationary"
        assert result.closing_speed_kmh == 0.0

    def test_zone_zone_direction_stationary_on_second_tick(self):
        zone_a = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        zone_b = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        coord, k, ps, now = self._make_zone_zone_coord(
            zone_a, zone_b, prev_dist=10000.0, prev_offset_s=60
        )
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=10000.0,
        ):
            result = coord._calc_pair(ps, zone_a.entity_id, zone_b.entity_id, now, set())
        assert result.direction == "stationary"

    def test_zone_zone_resync_hold_not_triggered(self):
        zone_a = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        zone_b = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        coord, k, ps, now = self._make_zone_zone_coord(zone_a, zone_b)
        ps.last_update_a = now - timedelta(seconds=3600)
        ps.last_update_b = now - timedelta(seconds=3600)
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=10000.0,
        ):
            coord._calc_pair(ps, zone_a.entity_id, zone_b.entity_id, now, set())
        assert coord._resync_holding[k] is False


# ---------------------------------------------------------------------------
# ED-B12: exactly one side is a scanner zone-fallback -> that side is a fixed point
# ---------------------------------------------------------------------------


class TestOneSideZoneFallbackDirection:
    """Alice is home via a presence scanner (no lat/lon, zone centre), Bob drives toward home."""

    _SCANNER = State("person.alice", "home", {})

    def _setup(self, radius=100.0):
        self.zone = make_zone_state("zone.home", 51.5, -0.1, radius=radius)
        self.alice = self._SCANNER
        hass = _make_hass(zone_states=[self.zone])
        coord = _make_coord_coordinator(
            entities=["person.alice", "device_tracker.bob"],
            entry_threshold_m=500.0,
            exit_threshold_m=500.0,
            hass=hass,
        )
        ps = coord._pair_states[pair_key("person.alice", "device_tracker.bob")]
        return coord, ps, datetime.now().astimezone()

    def _tick(self, coord, ps, t, bob_dist_m, alice=None, pending=("device_tracker.bob",)):
        bob = make_state(
            "device_tracker.bob",
            51.5 + bob_dist_m / 111_195.0,
            -0.1,
            accuracy=10,
            domain="device_tracker",
        )
        alice = alice or self.alice
        states = {"person.alice": alice, "zone.home": self.zone, "device_tracker.bob": bob}
        coord.hass.states.get.side_effect = states.get
        for e in pending:  # as intake does on each arrival
            coord._record_fix(e, states[e], t)
        return coord._calc_pair(ps, ps.entity_a_id, ps.entity_b_id, t, set(pending))

    def test_scanner_home_person_gets_direction_speed_eta(self):
        coord, ps, t0 = self._setup()
        first = self._tick(coord, ps, t0, 5000.0)
        assert first.direction is None  # first fix: no rate yet
        assert first.closing_speed_kmh is None
        for i, d in enumerate([4000.0, 3000.0, 2000.0, 1000.0], start=1):
            r = self._tick(coord, ps, t0 + timedelta(minutes=2 * i), d)
            assert r.direction == "approaching"
            assert r.closing_speed_kmh == pytest.approx(30.0, rel=0.02)
            assert r.eta_minutes == pytest.approx(r.distance_m / (30 / 3.6) / 60, rel=0.02)
        # driving away is diverging
        self._tick(coord, ps, t0 + timedelta(minutes=10), 2000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=12), 3000.0)
        assert r.direction == "diverging"

    def test_fixless_tick_holds_direction(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=3), 4000.0, pending=())
        assert r.direction == "approaching"

    def test_scanner_radius_is_not_gps_noise(self):
        # A 100 m move must register as a move even though the scanner zone radius is 200 m:
        # the scanner side is a fixed point, its radius is not measurement noise.
        coord, ps, t0 = self._setup(radius=200.0)
        self._tick(coord, ps, t0, 5000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=2), 4900.0)
        assert r.direction == "approaching"

    def test_scanner_keepalive_does_not_flap_direction(self):
        # The fixed scanner side cannot have moved (rate 0): its update re-checks the pair with
        # the GPS side's unchanged rate, so the verdict, speed and ETA stay.
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        for i, d in enumerate([4000.0, 3000.0, 2000.0], start=1):
            t = t0 + timedelta(minutes=2 * i)
            fix = self._tick(coord, ps, t, d)
            fixes = list(coord._fixes["device_tracker.bob"])
            r = self._tick(coord, ps, t + timedelta(seconds=30), d, pending=("person.alice",))
            assert r.direction == "approaching"
            assert r.closing_speed_kmh == pytest.approx(fix.closing_speed_kmh)
            assert r.eta_minutes == pytest.approx(fix.eta_minutes)
            assert coord._fixes["device_tracker.bob"] == fixes

    def test_small_move_commits_on_one_fix(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=2), 4960.0)  # 40 m in 2 min
        assert r.direction == "approaching"

    def test_gps_to_scanner_switch_no_unknown_flash(self):
        # Alice has real GPS near the zone centre, then drops to the scanner: her list is
        # emptied (never compared across the switch) and nothing flashes to unknown.
        coord, ps, t0 = self._setup()
        gps_alice = make_state("person.alice", 51.5003, -0.1, accuracy=10)
        self._tick(
            coord, ps, t0, 5000.0, alice=gps_alice, pending=("device_tracker.bob", "person.alice")
        )
        r = self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0, alice=gps_alice)
        assert r.direction == "approaching"
        r = self._tick(
            coord, ps, t0 + timedelta(minutes=2, seconds=30), 4000.0, pending=("person.alice",)
        )
        assert coord._fixes["person.alice"] == []
        assert r.direction == "approaching"
        assert r.closing_speed_kmh is not None
        r = self._tick(coord, ps, t0 + timedelta(minutes=4), 3000.0)
        assert r.direction == "approaching"

    def test_scanner_to_gps_switch_no_false_direction(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0)
        # Alice gets a GPS fix 1.5 km from the zone centre: distance jumps by km, not a drive.
        # Her first GPS fix has no rate yet: speed/ETA unknown, direction kept.
        gps_alice = make_state("person.alice", 51.5 + 1500 / 111_195.0, -0.1, accuracy=10)
        r = self._tick(
            coord, ps, t0 + timedelta(minutes=3), 4000.0, alice=gps_alice, pending=("person.alice",)
        )
        assert r.direction == "approaching"
        assert r.closing_speed_kmh is None
        assert r.eta_minutes is None

    def test_both_sides_scanner_stays_stationary(self):
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100.0)
        hass = _make_hass(zone_states=[zone])
        coord = _make_coord_coordinator(entities=["person.alice", "person.bob"], hass=hass)
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        states = {
            "person.alice": State("person.alice", "home", {}),
            "person.bob": State("person.bob", "home", {}),
            "zone.home": zone,
        }
        coord.hass.states.get.side_effect = states.get
        t0 = datetime.now().astimezone()
        for i in range(3):
            r = coord._calc_pair(
                ps,
                ps.entity_a_id,
                ps.entity_b_id,
                t0 + timedelta(minutes=2 * i),
                {"person.alice"},
            )
            assert r.direction == "stationary"
            assert r.closing_speed_kmh == 0.0

    def test_scanner_pair_teleport_is_ignored(self):
        coord, ps, t0 = self._setup()
        coord._max_speed_kmh = 1000.0
        self._tick(coord, ps, t0, 5000.0)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=3), 400_000.0)
        assert r.data_valid is True
        assert r.direction == "approaching"
        assert r.distance_m == pytest.approx(4000.0, rel=0.01)

    def test_silence_ends_in_stationary_after_hold(self):
        # Nothing reports for resync_silence_s: hold for resync_hold_s, then Stationary/0/no ETA.
        coord, ps, t0 = self._setup()
        coord._resync_silence_s = 600.0
        coord._resync_hold_s = 60.0
        k = pair_key("person.alice", "device_tracker.bob")
        self._tick(coord, ps, t0, 5000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0)
        assert r.direction == "approaching"
        ps.last_update_a = ps.last_update_b = t0 + timedelta(minutes=2)
        self._tick(coord, ps, t0 + timedelta(minutes=13), 4000.0, pending=())  # hold arms
        assert coord._resync_holding[k] is True
        assert ps.direction == "approaching"  # frozen during the hold
        r = self._tick(coord, ps, t0 + timedelta(minutes=14, seconds=30), 4000.0, pending=())
        assert coord._resync_holding[k] is False
        assert (r.direction, r.closing_speed_kmh, r.eta_minutes) == ("stationary", 0.0, None)

    @pytest.mark.parametrize("gps_id", ["device_tracker.bob", "person.bob"])
    def test_silent_gps_side_not_masked_by_scanner_keepalives(self, gps_id):
        # Alice (scanner) keeps emitting keepalives; the GPS phone dies. Her keepalives must
        # not keep the pair "fresh": the hold arms, and its expiry lands on stationary/0
        # instead of a frozen "approaching / ETA" for hours. gps_id param flips which side is entity_a.
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100.0)
        alice = self._SCANNER
        hass = _make_hass(zone_states=[zone])
        coord = _make_coord_coordinator(
            entities=["person.alice", gps_id],
            entry_threshold_m=500.0,
            exit_threshold_m=500.0,
            resync_silence_s=600.0,
            resync_hold_s=60.0,
            hass=hass,
        )
        k = pair_key("person.alice", gps_id)
        ps = coord._pair_states[k]
        t0 = datetime.now().astimezone()
        domain = gps_id.split(".")[0]

        def tick(t, km, pending):
            bob = make_state(gps_id, 51.5 + km / 111.2, -0.1, accuracy=10, domain=domain)
            hass.states.get.side_effect = {
                "person.alice": alice,
                "zone.home": zone,
                gps_id: bob,
            }.get
            if "person.alice" in pending:
                setattr(
                    ps, "last_update_a" if ps.entity_a_id == "person.alice" else "last_update_b", t
                )
            if gps_id in pending:
                setattr(ps, "last_update_a" if ps.entity_a_id == gps_id else "last_update_b", t)
            for e in pending:
                coord._record_fix(e, hass.states.get(e), t)
            return coord._calc_pair(ps, ps.entity_a_id, ps.entity_b_id, t, set(pending))

        tick(t0, 5.0, {gps_id})
        tick(t0 + timedelta(minutes=2), 4.0, {gps_id})
        r = tick(t0 + timedelta(minutes=4), 3.0, {gps_id})
        assert r.direction == "approaching" and r.eta_minutes is not None
        # Phone dies at +4 min; alice's keepalives continue. Bob's rate holds until he
        # has been silent for GPS silence (10 min), then counts as 0.
        r = tick(t0 + timedelta(minutes=10), 3.0, {"person.alice"})
        assert coord._resync_holding[k] is False  # only 6 min silent: not yet stale
        assert r.direction == "approaching"
        r = tick(t0 + timedelta(minutes=15), 3.0, {"person.alice"})
        assert coord._resync_holding[k] is True
        assert (r.direction, r.closing_speed_kmh, r.eta_minutes) == ("stationary", 0.0, None)
        for minutes in (16.5, 60, 600):
            r = tick(t0 + timedelta(minutes=minutes), 3.0, {"person.alice"})
            assert r.direction == "stationary", minutes
            assert r.closing_speed_kmh == 0.0
            assert r.eta_minutes is None
