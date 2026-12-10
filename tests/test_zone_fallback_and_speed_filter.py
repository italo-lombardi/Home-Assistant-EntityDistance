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
# Speed filter — noise budget and co-location guard
# ---------------------------------------------------------------------------


class TestSpeedFilterNoiseBudget:
    """Accuracy-adjusted speed filter: GPS bounce in same car must not reject."""

    def _run_speed_filter(
        self,
        prev_dist,
        new_dist,
        delta_s,
        acc_a,
        acc_b,
        prev_acc_a=None,
        prev_acc_b=None,
        max_speed_kmh=1000.0,
    ):

        coord = _make_coord_coordinator(max_speed_kmh=max_speed_kmh)
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]

        now = datetime.now().astimezone()
        ps.speed_base_distance_m = prev_dist
        ps.speed_base_time = now - timedelta(seconds=delta_s)
        ps.accuracy_a = prev_acc_a
        ps.accuracy_b = prev_acc_b

        state_a = make_state("person.alice", 51.5, -0.1, accuracy=acc_a)
        state_b = make_state("person.bob", 51.5, -0.1, accuracy=acc_b)
        coord.hass.states.get.side_effect = lambda eid: (
            state_a if eid == "person.alice" else state_b
        )
        coord.hass.states.async_all.return_value = []

        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=new_dist,
        ):
            result = coord._calc_pair(ps, "person.alice", "person.bob", now, set())
        return result

    def test_gps_bounce_in_same_car_passes(self):
        # Two phones in same car. Bounce-back: 1285m delta in 5s = 924 km/h raw.
        # noise_budget = 200+200+200+200=800m, adjusted=485m → 349 km/h < 1000. Passes.
        result = self._run_speed_filter(
            prev_dist=1285.0,
            new_dist=0.0,
            delta_s=5.0,
            acc_a=200.0,
            acc_b=200.0,
            prev_acc_a=200.0,
            prev_acc_b=200.0,
            max_speed_kmh=1000.0,
        )
        assert result.data_valid is True

    def test_true_teleport_rejected(self):
        # 50km jump in 60s, small accuracy. adjusted_delta >> threshold.
        result = self._run_speed_filter(
            prev_dist=0.0,
            new_dist=50_000.0,
            delta_s=60.0,
            acc_a=10.0,
            acc_b=10.0,
            prev_acc_a=10.0,
            prev_acc_b=10.0,
            max_speed_kmh=1000.0,
        )
        assert result.data_valid is False
        assert result.last_error == "speed_filter"

    def test_none_accuracy_degrades_to_raw_behavior(self):
        # No accuracy reported → noise_budget=0, adjusted=raw delta.
        # 50km/60s = 3000 km/h > 1000 → rejected.
        result = self._run_speed_filter(
            prev_dist=0.0,
            new_dist=50_000.0,
            delta_s=60.0,
            acc_a=None,
            acc_b=None,
            prev_acc_a=None,
            prev_acc_b=None,
            max_speed_kmh=1000.0,
        )
        assert result.data_valid is False
        assert result.last_error == "speed_filter"

    def test_colocation_guard_skips_filter(self):
        # prev_dist=0, new_dist=5m → abs(5-0)=5m.
        # noise_budget = 50+50+50+50=200m → 5 <= 200 → guard false → block skipped.
        # Filter skipped entirely.
        result = self._run_speed_filter(
            prev_dist=0.0,
            new_dist=5.0,
            delta_s=5.0,
            acc_a=50.0,
            acc_b=50.0,
            prev_acc_a=50.0,
            prev_acc_b=50.0,
            max_speed_kmh=1.0,  # absurdly low — would trigger on raw
        )
        assert result.data_valid is True

    def test_speed_filter_disabled_when_max_speed_zero(self):
        result = self._run_speed_filter(
            prev_dist=0.0,
            new_dist=100_000.0,
            delta_s=10.0,
            acc_a=10.0,
            acc_b=10.0,
            max_speed_kmh=0.0,
        )
        assert result.data_valid is True


class TestSpeedFilterSparseFixBaseline:
    """K12: the filter baseline is the last real movement, not the last tick/update.

    A phone that is silent for minutes and then reports a far-away fix must be measured
    against the time since the pair last MOVED, not the seconds since a fix-less timer
    tick (which gave ~1200 km/h for a real 60 km/h drive and rejected the fix).
    """

    def _calc(self, coord, ps, now, dist, pending, acc=5.0):
        state_a = make_state("person.alice", 51.5, -0.1, accuracy=acc)
        state_b = make_state("person.bob", 51.5, -0.1, accuracy=acc)
        coord.hass.states.get.side_effect = lambda eid: (
            state_a if eid == "person.alice" else state_b
        )
        coord.hass.states.async_all.return_value = []
        with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=dist):
            return coord._calc_pair(ps, "person.alice", "person.bob", now, pending)

    def _seeded(self, max_speed_kmh=1000.0):
        coord = _make_coord_coordinator(max_speed_kmh=max_speed_kmh)
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        t0 = datetime.now().astimezone()
        assert self._calc(coord, ps, t0, 1000.0, {"person.alice", "person.bob"}).data_valid
        return coord, ps, t0

    def test_sparse_fix_after_timer_tick_is_not_rejected(self):
        coord, ps, t0 = self._seeded()
        # fix-less timer tick 30 s before the next real fix (the old code re-stamped here)
        assert self._calc(coord, ps, t0 + timedelta(seconds=570), 1000.0, set()).data_valid
        # 10 km further after 10 min = 60 km/h; old baseline gave ~1200 km/h and rejected
        result = self._calc(coord, ps, t0 + timedelta(seconds=600), 11_000.0, {"person.bob"})
        assert result.data_valid is True
        assert result.distance_m == 11_000.0

    def test_other_device_updates_do_not_reset_baseline(self):
        coord, ps, t0 = self._seeded()
        # the OTHER device keeps reporting with sub-noise jitter (<= noise budget 20 m)
        for offset, d in ((120, 1004.0), (300, 998.0), (590, 1003.0)):
            assert self._calc(
                coord, ps, t0 + timedelta(seconds=offset), d, {"person.alice"}
            ).data_valid
        result = self._calc(coord, ps, t0 + timedelta(seconds=600), 11_000.0, {"person.bob"})
        assert result.data_valid is True

    def test_still_pair_with_both_devices_reporting_keeps_filter_armed(self):
        """Both devices keep reporting a still pair for an hour: a bogus 30 km jump is
        judged against the recent confirmation, not 1 h of stillness (30 km/h)."""
        coord, ps, t0 = self._seeded()
        for minute in range(1, 61):
            t = t0 + timedelta(minutes=minute)
            ps.last_update_a = ps.last_update_b = t  # both arrivals, sub-noise jitter
            ps.last_pos_update_a = ps.last_pos_update_b = t
            assert self._calc(coord, ps, t, 1002.0, {"person.alice", "person.bob"}).data_valid
        t = t0 + timedelta(minutes=60, seconds=30)
        ps.last_update_a = t
        ps.last_pos_update_a = t
        result = self._calc(coord, ps, t, 31_000.0, {"person.alice"})
        assert result.data_valid is False
        assert result.last_error == "speed_filter"

    def test_silent_device_keeps_baseline_old_despite_other_device_reporting(self):
        """A silent (last_update old) while B reports within noise: baseline stays at the
        silence start, so A's far fix after 10 min (60 km/h) is accepted."""
        coord, ps, t0 = self._seeded()
        ps.last_update_a = t0
        ps.last_pos_update_a = t0
        for offset in (120, 300, 590):
            t = t0 + timedelta(seconds=offset)
            ps.last_update_b = t
            ps.last_pos_update_b = t
            assert self._calc(coord, ps, t, 1003.0, {"person.bob"}).data_valid
        t = t0 + timedelta(seconds=600)
        ps.last_update_a = t
        ps.last_pos_update_a = t
        assert self._calc(coord, ps, t, 11_000.0, {"person.alice"}).data_valid

    def test_real_teleport_after_ticks_is_still_rejected(self):
        coord, ps, t0 = self._seeded()
        assert self._calc(coord, ps, t0 + timedelta(seconds=570), 1000.0, set()).data_valid
        # 1000 km in 10 min = 6000 km/h
        result = self._calc(coord, ps, t0 + timedelta(seconds=600), 1_000_000.0, {"person.bob"})
        assert result.data_valid is False
        assert result.last_error == "speed_filter"

    def test_rejected_state_stays_rejected_until_plausible(self):
        coord, ps, t0 = self._seeded()
        assert not self._calc(
            coord, ps, t0 + timedelta(seconds=600), 1_000_000.0, {"person.bob"}
        ).data_valid
        # same bad state on the next fix-less tick: still implausible (5450 km/h)
        again = self._calc(coord, ps, t0 + timedelta(seconds=660), 1_000_000.0, set())
        assert again.data_valid is False
        assert again.last_error == "speed_filter"
        # after 4 h the same jump implies ~250 km/h: accepted, baseline moves
        later = self._calc(coord, ps, t0 + timedelta(hours=4), 1_000_000.0, set())
        assert later.data_valid is True
        assert ps.speed_base_distance_m == 1_000_000.0


class TestSpeedFilterSilentDevice:
    """n=2: a silent device's first sparse fix is judged over ITS silence, not the other
    device's last update."""

    def _calc(self, pending, prev_update_a, new_dist=11_500.0):
        coord = _make_coord_coordinator(max_speed_kmh=1000.0)
        ps = coord._pair_states[pair_key("person.alice", "person.bob")]
        now = datetime.now().astimezone()
        ps.speed_base_distance_m = 1000.0
        ps.speed_base_time = now - timedelta(seconds=30)  # Bob's last update re-stamped it
        ps.prev_update_a = None if prev_update_a is None else now - timedelta(seconds=prev_update_a)
        state_a = make_state("person.alice", 51.5, -0.1, accuracy=10.0)
        state_b = make_state("person.bob", 51.5, -0.1, accuracy=10.0)
        coord.hass.states.get.side_effect = lambda eid: (
            state_a if eid == "person.alice" else state_b
        )
        coord.hass.states.async_all.return_value = []
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance", return_value=new_dist
        ):
            return coord._calc_pair(ps, "person.alice", "person.bob", now, pending)

    def test_silent_device_first_fix_not_rejected(self):
        # ~10.5 km in 600 s of Alice silence = ~63 km/h, not 10.5 km in 30 s = 1260 km/h.
        assert self._calc({"person.alice"}, 600).data_valid is True

    def test_teleport_still_rejected_over_silence(self):
        # 450 km over the same 600 s of silence is still impossible.
        r = self._calc({"person.alice"}, 600, new_dist=450_000.0)
        assert r.last_error == "speed_filter"

    def test_other_device_pending_keeps_baseline(self):
        # Bob (not Alice) arrived: Alice's old silence is irrelevant -> still filtered.
        assert self._calc({"person.bob"}, 600).last_error == "speed_filter"

    def test_no_previous_arrival_keeps_baseline(self):
        assert self._calc({"person.alice"}, None).last_error == "speed_filter"


class TestPrevUpdateTracking:
    def test_prev_update_is_arrival_before_the_batch(self):
        coord = _make_coord_coordinator()
        k = pair_key("person.alice", "person.bob")
        ps = coord._pair_states[k]
        coord._debouncer = MagicMock()
        coord._debouncer.async_call = MagicMock(return_value=None)
        coord.hass.async_create_task = MagicMock()
        coord._entity_to_pairs = {"person.alice": [k], "person.bob": [k]}
        coord._pending_updates = set()
        coord._pending_fixes = set()
        t_old = datetime.now().astimezone() - timedelta(minutes=10)
        ps.last_pos_update_a = t_old

        def _ev(eid):
            return MagicMock(
                data={"entity_id": eid, "old_state": None, "new_state": MagicMock(state="x")}
            )

        coord._async_state_changed(_ev("person.alice"))
        coord._async_state_changed(_ev("person.alice"))  # same batch: must not move it
        coord._async_state_changed(_ev("person.bob"))
        coord._async_state_changed(_ev("person.bob"))
        assert ps.prev_update_a == t_old
        assert ps.prev_update_b is None


class TestSpeedFilterRealZone:
    """ED-B13: a real zone.* side is a fixed point, so the person's teleport is still filtered."""

    def _setup(self, max_speed_kmh=1000.0):
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100.0)
        alice = make_state("person.alice", 51.5, -0.1, accuracy=5.0)
        hass = _make_hass(zone_states=[zone], extra={alice.entity_id: alice})
        coord = _make_coord_coordinator(
            entities=["person.alice", "zone.home"], max_speed_kmh=max_speed_kmh, hass=hass
        )
        ps = coord._pair_states[pair_key("person.alice", "zone.home")]
        return coord, ps

    def _calc(self, coord, ps, now, dist, pending=frozenset({"person.alice"})):
        with patch("custom_components.entity_distance.coordinator.ha_distance", return_value=dist):
            return coord._calc_pair(ps, ps.entity_a_id, ps.entity_b_id, now, set(pending))

    def test_person_teleport_vs_zone_rejected(self):
        coord, ps = self._setup()
        t0 = datetime.now().astimezone()
        assert self._calc(coord, ps, t0, 12_000.0).data_valid
        assert self._calc(coord, ps, t0 + timedelta(minutes=1), 12_000.0).data_valid
        bad = self._calc(coord, ps, t0 + timedelta(minutes=2), 300_000.0)
        assert bad.data_valid is False
        assert bad.last_error == "speed_filter"
        assert bad.distance_m == 12_000.0  # last good value held
        ok = self._calc(coord, ps, t0 + timedelta(minutes=3), 12_000.0)
        assert ok.data_valid is True

    def test_real_zone_keeps_baseline(self):
        coord, ps = self._setup()
        t0 = datetime.now().astimezone()
        self._calc(coord, ps, t0, 1000.0)
        assert ps.speed_base_distance_m == 1000.0
        assert ps.speed_base_time == t0

    def test_real_zone_still_pair_baseline_refreshed_by_person_arrival(self):
        # The zone side never updates; only the person's last arrival freshens the baseline.
        coord, ps = self._setup()
        t0 = datetime.now().astimezone()
        self._calc(coord, ps, t0, 1000.0)
        ps.last_update_a = t0 + timedelta(minutes=5)
        ps.last_pos_update_a = t0 + timedelta(minutes=5)
        self._calc(coord, ps, t0 + timedelta(minutes=6), 1000.0)
        assert ps.speed_base_time == t0 + timedelta(minutes=5)

    def test_real_zone_baseline_not_refreshed_without_person_arrival(self):
        coord, ps = self._setup()
        t0 = datetime.now().astimezone()
        self._calc(coord, ps, t0, 1000.0)
        self._calc(coord, ps, t0 + timedelta(minutes=6), 1000.0)
        assert ps.speed_base_time == t0

    def test_scanner_fallback_side_clears_baseline(self):
        coord, ps = self._setup()
        t0 = datetime.now().astimezone()
        self._calc(coord, ps, t0, 1000.0)
        coord.hass.states.get.side_effect = lambda eid: (
            State("person.alice", "home", {})
            if eid == "person.alice"
            else make_zone_state("zone.home", 51.5, -0.1, radius=100.0)
        )
        coord.hass.states.async_all.return_value = [make_zone_state("zone.home", 51.5, -0.1)]
        self._calc(coord, ps, t0 + timedelta(seconds=60), 50.0)
        assert ps.speed_base_distance_m is None
        assert ps.speed_base_time is None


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

    def test_zone_fallback_speed_filter_skipped(self):
        # Person transitions from GPS (500m away) to zone fallback (0m).
        # prev_distance_m=500m, new=5m, delta_s=5s → raw 360 km/h.
        # Speed filter must be skipped because zone_fallback_a=True.
        person = State("person.alice", "home", {})
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        other = make_state("person.bob", 51.5, -0.1, accuracy=10)
        result = self._calc_pair_with_zone(
            person,
            zone,
            other,
            max_speed_kmh=50.0,  # low threshold — would reject raw delta
            prev_dist=500.0,
            prev_calc_offset_s=5,
        )
        assert result.data_valid is True
        assert result.last_error != "speed_filter"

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
        # centroid. The hold branch used to re-seed prev_/last_fix_ with that centroid
        # distance, undoing the zone-fallback null-out and handing the expiry tick a
        # bogus baseline.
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
        assert ps.last_fix_distance_m is None
        assert ps.last_fix_time is None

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
# Direction computed for true zone-vs-person pairs
# ---------------------------------------------------------------------------


class TestDirectionZoneVsPerson:
    """Direction/speed/ETA must be computed when one entity is a real zone (not zone_fallback)."""

    def test_true_zone_vs_person_direction_approaching(self):
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        person = make_state("person.bob", 51.6, -0.2, accuracy=10)
        hass = _make_hass(zone_states=[zone], extra={person.entity_id: person})
        coord = _make_coord_coordinator(
            entities=["zone.home", "person.bob"],
            hass=hass,
        )
        k = pair_key("zone.home", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.prev_distance_m = 500.0
        ps.prev_calc_time = now - timedelta(seconds=60)
        ps.last_fix_distance_m = 500.0  # F1: direction baseline is last_fix_*
        ps.last_fix_time = now - timedelta(seconds=60)
        # F2: 500→100 is a −400m unambiguous move → commits approaching on first fix
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100.0,  # closer → approaching
        ):
            result = coord._calc_pair(ps, "zone.home", "person.bob", now, {"person.bob"})
        assert result.direction == "approaching"
        assert result.closing_speed_kmh is not None

    def test_true_zone_vs_person_direction_diverging(self):
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        person = make_state("person.bob", 51.6, -0.2, accuracy=10)
        hass = _make_hass(zone_states=[zone], extra={person.entity_id: person})
        coord = _make_coord_coordinator(
            entities=["zone.home", "person.bob"],
            hass=hass,
        )
        k = pair_key("zone.home", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.prev_distance_m = 100.0
        ps.prev_calc_time = now - timedelta(seconds=60)
        ps.last_fix_distance_m = 100.0  # F1: direction baseline is last_fix_*
        ps.last_fix_time = now - timedelta(seconds=60)
        # F2: 100→1500 is a +1400m unambiguous move → commits diverging on first fix
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=1500.0,  # farther → diverging
        ):
            result = coord._calc_pair(ps, "zone.home", "person.bob", now, {"person.bob"})
        assert result.direction == "diverging"

    def test_zone_vs_person_gps_teleport_rejected(self):
        # Person GPS jumps 99.5km in 60s → ~5970 km/h, max=150 → direction must be None
        # prev_distance_m must also be nulled so next tick starts fresh
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        person = make_state("person.bob", 51.6, -0.2, accuracy=10)
        hass = _make_hass(zone_states=[zone], extra={person.entity_id: person})
        coord = _make_coord_coordinator(
            entities=["zone.home", "person.bob"],
            max_speed_kmh=150.0,
            hass=hass,
        )
        k = pair_key("zone.home", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.prev_distance_m = 500.0
        ps.prev_calc_time = now - timedelta(seconds=60)
        ps.last_fix_distance_m = 500.0  # F1: teleport measured against last_fix baseline
        ps.last_fix_time = now - timedelta(seconds=60)
        ps.direction = "approaching"  # must be cleared by teleport rejection
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100000.0,
        ):
            result = coord._calc_pair(ps, "zone.home", "person.bob", now, set())
        assert result.direction is None
        assert result.closing_speed_kmh is None
        assert result.prev_distance_m is None  # baseline nulled so next tick starts fresh

    def test_zone_vs_person_gps_teleport_rejected_when_speed_disabled(self):
        # max_speed_kmh=0 (disabled) must still reject GPS teleport for direction via DEFAULT_MAX_SPEED_KMH
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        person = make_state("person.bob", 51.6, -0.2, accuracy=10)
        hass = _make_hass(zone_states=[zone], extra={person.entity_id: person})
        coord = _make_coord_coordinator(
            entities=["zone.home", "person.bob"],
            max_speed_kmh=0.0,  # speed filter disabled
            hass=hass,
        )
        k = pair_key("zone.home", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.prev_distance_m = 500.0
        ps.prev_calc_time = now - timedelta(seconds=60)
        ps.last_fix_distance_m = 500.0  # F1: teleport measured against last_fix baseline
        ps.last_fix_time = now - timedelta(seconds=60)
        ps.direction = "approaching"  # must be cleared by teleport rejection
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=500000.0,  # ~29970 km/h — well above DEFAULT_MAX_SPEED_KMH=1000
        ):
            result = coord._calc_pair(ps, "zone.home", "person.bob", now, set())
        assert result.direction is None
        assert result.prev_distance_m is None

    def test_zone_vs_person_zero_interval_fix_holds_direction(self):
        # Same-instant real fix (delta_s=0, below DIRECTION_MIN_INTERVAL_S): F5 computes no
        # direction/speed and HOLDS the last committed direction rather than nulling it.
        zone = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        person = make_state("person.bob", 51.6, -0.2, accuracy=10)
        hass = _make_hass(zone_states=[zone], extra={person.entity_id: person})
        coord = _make_coord_coordinator(
            entities=["zone.home", "person.bob"],
            hass=hass,
        )
        k = pair_key("zone.home", "person.bob")
        ps = coord._pair_states[k]
        now = datetime.now().astimezone()
        ps.prev_distance_m = 500.0
        ps.prev_calc_time = now  # same instant → delta_s=0
        ps.last_fix_distance_m = 500.0
        ps.last_fix_time = now  # same instant → zero real-fix interval (< 5s floor)
        ps.direction = "approaching"  # F5: a sub-interval real fix HOLDS the last direction
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=100.0,
        ):
            result = coord._calc_pair(ps, "zone.home", "person.bob", now, {"person.bob"})
        # delta_s below DIRECTION_MIN_INTERVAL_S → no direction/speed computed; the last
        # committed direction is held (not nulled), and no junk closing speed is written.
        assert result.direction == "approaching"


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
            ps.last_fix_distance_m = prev_dist  # F1: direction baseline is last_fix_*
            ps.last_fix_time = now - timedelta(seconds=prev_offset_s or 60)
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

    def test_zone_zone_speed_filter_skipped(self):
        # No speed-filter baseline exists on the first tick of a zone pair — data_valid
        # is not affected by large distance deltas. The patched distance also triggers the
        # direction teleport guard (~36000 km/h > DEFAULT_MAX_SPEED_KMH=1000), so direction
        # stays None and prev_distance_m is nulled. In production zone-zone pairs always
        # return the same distance (fixed points), so the teleport guard never fires there.
        zone_a = make_zone_state("zone.home", 51.5, -0.1, radius=100)
        zone_b = make_zone_state("zone.work", 51.6, -0.2, radius=50)
        coord, k, ps, now = self._make_zone_zone_coord(
            zone_a, zone_b, prev_dist=100.0, prev_offset_s=10
        )
        ps.direction = "approaching"  # must be cleared by teleport rejection
        with patch(
            "custom_components.entity_distance.coordinator.ha_distance",
            return_value=50000.0,  # ~36000 km/h — no filter baseline, direction teleport guard fires
        ):
            result = coord._calc_pair(ps, zone_a.entity_id, zone_b.entity_id, now, set())
        assert result.data_valid is True
        assert result.last_error != "speed_filter"
        assert result.direction is None  # teleport guard fired
        assert result.prev_distance_m is None  # baseline nulled by teleport guard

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
        return coord._calc_pair(ps, ps.entity_a_id, ps.entity_b_id, t, set(pending))

    def test_scanner_home_person_gets_direction_speed_eta(self):
        coord, ps, t0 = self._setup()
        first = self._tick(coord, ps, t0, 5000.0)
        assert first.direction is None  # first fix only seeds the baseline
        for i, d in enumerate([4000.0, 3000.0, 2000.0, 1000.0], start=1):
            r = self._tick(coord, ps, t0 + timedelta(minutes=2 * i), d)
            assert r.direction == "approaching"
            assert r.closing_speed_kmh == pytest.approx(30.0 - 0.6, abs=1.5)
            assert r.eta_minutes is not None and r.eta_minutes > 0
        # driving away is diverging
        r = self._tick(coord, ps, t0 + timedelta(minutes=10), 2000.0)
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

    def test_hysteresis_still_requires_two_fixes_for_marginal_move(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        r1 = self._tick(coord, ps, t0 + timedelta(minutes=2), 4960.0)  # 40 m: marginal
        assert r1.direction == "stationary"
        r2 = self._tick(coord, ps, t0 + timedelta(minutes=4), 4920.0)
        assert r2.direction == "approaching"

    def test_scanner_keepalive_does_not_flap_direction_or_baseline(self):
        # The fixed scanner side cannot have moved: its own update is not a fix, so it must not
        # commit stationary/0, advance the baseline, or change the held verdict.
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        for i, d in enumerate([4000.0, 3000.0, 2000.0], start=1):
            t = t0 + timedelta(minutes=2 * i)
            fix = self._tick(coord, ps, t, d)
            base = (ps.last_fix_distance_m, ps.last_fix_time)
            r = self._tick(coord, ps, t + timedelta(seconds=30), d, pending=("person.alice",))
            assert r.direction == "approaching"
            assert r.closing_speed_kmh == fix.closing_speed_kmh
            assert r.eta_minutes == fix.eta_minutes
            assert (ps.last_fix_distance_m, ps.last_fix_time) == base

    def test_scanner_keepalives_do_not_reset_marginal_move_hysteresis(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        t1 = t0 + timedelta(minutes=2)
        assert self._tick(coord, ps, t1, 4960.0).direction == "stationary"
        assert ps.direction_candidate_count == 1
        self._tick(coord, ps, t1 + timedelta(seconds=30), 4960.0, pending=("person.alice",))
        assert ps.direction_candidate_count == 1
        r = self._tick(coord, ps, t0 + timedelta(minutes=4), 4920.0)
        assert r.direction == "approaching"

    def test_gps_to_scanner_switch_restarts_baseline_without_fake_direction(self):
        # Alice has real GPS at the zone centre, then drops to the scanner: the coordinates
        # swap between a GPS fix and the zone centre, which must not look like movement.
        coord, ps, t0 = self._setup()
        gps_alice = make_state("person.alice", 51.5003, -0.1, accuracy=10)
        self._tick(coord, ps, t0, 5000.0, alice=gps_alice)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 5000.0, alice=gps_alice)
        ps.direction = "approaching"  # stale verdict from the GPS era
        r = self._tick(coord, ps, t0 + timedelta(minutes=4), 5000.0, pending=("person.alice",))
        assert r.direction is None  # flags changed: no direction for that tick
        assert ps.last_fix_time is None  # baseline dropped; the scanner's update is not a fix
        r = self._tick(coord, ps, t0 + timedelta(minutes=6), 4000.0)
        assert r.direction is None  # Bob's next fix re-seeds
        r = self._tick(coord, ps, t0 + timedelta(minutes=8), 3000.0)
        assert r.direction == "approaching"

    def test_scanner_to_gps_switch_no_false_direction(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 4000.0)
        # Alice gets a GPS fix 1.5 km from the zone centre: distance jumps by km, not a drive
        gps_alice = make_state("person.alice", 51.5 + 1500 / 111_195.0, -0.1, accuracy=10)
        r = self._tick(
            coord, ps, t0 + timedelta(minutes=4), 4000.0, alice=gps_alice, pending=("person.alice",)
        )
        assert r.direction is None
        assert ps.direction_candidate is None

    def test_timer_tick_flag_switch_resets_baseline_next_fix_seeds(self):
        coord, ps, t0 = self._setup()
        gps_alice = make_state("person.alice", 51.5003, -0.1, accuracy=10)
        self._tick(coord, ps, t0, 5000.0, alice=gps_alice)
        self._tick(coord, ps, t0 + timedelta(minutes=2), 5000.0, alice=gps_alice)
        self._tick(coord, ps, t0 + timedelta(minutes=3), 5000.0, pending=())
        assert ps.last_fix_time is None  # baseline dropped, no fix to re-seed it yet
        r = self._tick(coord, ps, t0 + timedelta(minutes=4), 4000.0)
        assert r.direction is None  # this fix seeds
        r = self._tick(coord, ps, t0 + timedelta(minutes=6), 3000.0)
        assert r.direction == "approaching"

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
        assert ps.last_fix_distance_m is None

    def test_scanner_pair_teleport_still_rejected_for_direction(self):
        coord, ps, t0 = self._setup()
        self._tick(coord, ps, t0, 5000.0)
        r = self._tick(coord, ps, t0 + timedelta(minutes=1), 400_000.0)
        assert r.direction is None
        assert ps.last_fix_distance_m is None

    def test_resync_hold_expiry_keeps_scanner_baseline_and_commits_direction(self):
        # K15 interplay: the hold must not re-seed the baseline with a zone-centre distance,
        # and the expiry tick measures the real move over the silence against the old baseline.
        coord, ps, t0 = self._setup()
        coord._resync_silence_s = 600.0
        coord._resync_hold_s = 60.0
        k = pair_key("person.alice", "device_tracker.bob")
        seed = self._tick(coord, ps, t0, 5000.0).distance_m
        ps.last_update_a = ps.last_update_b = t0
        self._tick(coord, ps, t0 + timedelta(minutes=11), 5000.0, pending=())  # hold arms
        assert coord._resync_holding[k] is True
        assert ps.last_fix_distance_m == seed  # not re-seeded during the hold
        r = self._tick(coord, ps, t0 + timedelta(minutes=12, seconds=30), 3000.0, pending=())
        assert coord._resync_holding[k] is False
        assert r.direction == "approaching"

    @pytest.mark.parametrize("gps_id", ["device_tracker.bob", "person.bob"])
    def test_silent_gps_side_not_masked_by_scanner_keepalives(self, gps_id):
        # Alice (scanner) keeps emitting keepalives; the GPS phone dies. Her keepalives must
        # not keep the pair "fresh": the hold arms, and its expiry tick lands on stationary/0
        # (delta 0 against the last fix, same as the both-silent pair path) instead of a frozen
        # "approaching / ETA" for hours. gps_id param flips which side is entity_a.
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
            return coord._calc_pair(ps, ps.entity_a_id, ps.entity_b_id, t, set(pending))

        tick(t0, 5.0, {gps_id})
        tick(t0 + timedelta(minutes=2), 4.0, {gps_id})
        r = tick(t0 + timedelta(minutes=4), 3.0, {gps_id})
        assert r.direction == "approaching" and r.eta_minutes is not None
        # Phone dies at +4 min; alice's keepalives continue.
        r = tick(t0 + timedelta(minutes=10), 3.0, {"person.alice"})
        assert coord._resync_holding[k] is False  # only 6 min silent: not yet stale
        r = tick(t0 + timedelta(minutes=15), 3.0, {"person.alice"})
        assert coord._resync_holding[k] is True
        for minutes in (16.5, 60, 600):
            r = tick(t0 + timedelta(minutes=minutes), 3.0, {"person.alice"})
            assert r.direction == "stationary", minutes
            assert r.closing_speed_kmh == 0.0
            assert r.eta_minutes is None
