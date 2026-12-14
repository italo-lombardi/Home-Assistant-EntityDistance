from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import itertools
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CoreState, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.location import distance as ha_distance

from .const import (
    ALTITUDE_MAX_M,
    ALTITUDE_MIN_M,
    BUCKET_FAR,
    BUCKET_MID,
    BUCKET_NEAR,
    BUCKET_VERY_FAR,
    BUCKET_VERY_NEAR,
    CONF_ALTITUDE_ALIGNED_THRESHOLD_M,
    CONF_DEBOUNCE_S,
    CONF_ENTITIES,
    CONF_GRACE_WINDOW_S,
    CONF_MAX_ACCURACY_M,
    CONF_MAX_SPEED_KMH,
    CONF_MAX_VERTICAL_ACCURACY_M,
    CONF_MIN_UPDATES_RELIABLE,
    CONF_PROXIMITY_ZONE,
    CONF_REQUIRE_RELIABLE,
    CONF_RESYNC_HOLD_S,
    CONF_RESYNC_SILENCE_S,
    CONF_UPDATES_WINDOW_S,
    CONF_ZONE_FAR_M,
    CONF_ZONE_MID_M,
    CONF_ZONE_NEAR_M,
    CONF_ZONE_VERY_NEAR_M,
    CONFIDENT_MOVE_FACTOR,
    DEFAULT_ALTITUDE_ALIGNED_THRESHOLD_M,
    DEFAULT_DEBOUNCE_S,
    DEFAULT_GRACE_WINDOW_S,
    DEFAULT_MAX_ACCURACY_M,
    DEFAULT_MAX_SPEED_KMH,
    DEFAULT_MAX_VERTICAL_ACCURACY_M,
    DEFAULT_MIN_UPDATES_RELIABLE,
    DEFAULT_PROXIMITY_ZONE,
    DEFAULT_REQUIRE_RELIABLE,
    DEFAULT_RESYNC_HOLD_S,
    DEFAULT_RESYNC_SILENCE_S,
    DEFAULT_UPDATES_WINDOW_S,
    DEFAULT_ZONE_FAR_M,
    DEFAULT_ZONE_MID_M,
    DEFAULT_ZONE_NEAR_M,
    DEFAULT_ZONE_VERY_NEAR_M,
    DIRECTION_APPROACHING,
    DIRECTION_DIVERGING,
    DIRECTION_MIN_INTERVAL_S,
    DIRECTION_STATIONARY,
    DOMAIN,
    ETA_MIN_SPEED_KMH,
    MAX_TRACKER_SPEED_KMH,
    MIN_CALC_ELAPSED_S,
    MOVER_HOLD_MAX_S,
    STATIONARY_CONFIRM_S,
    STATIONARY_THRESHOLD_FACTOR,
    STATIONARY_THRESHOLD_MIN_M,
)
from .models import GroupData, PairState, SpeedUnitDetector, count_in_window, pair_key

_LOGGER = logging.getLogger(__name__)


def _is_zone(state: State) -> bool:
    return state.entity_id.startswith("zone.")


def _same_position(old_state: State | None, new_state: State | None) -> bool:
    """True when both states carry numeric, exactly equal latitude/longitude and equal state.

    Anything else (missing/non-numeric coordinates, no old state) is a normal fix.
    A zone's state is its occupancy count, not a position: only its coordinates count.
    """
    if old_state is None or new_state is None:
        return False
    if old_state.state != new_state.state and not new_state.entity_id.startswith("zone."):
        return False
    for key in ("latitude", "longitude"):
        old, new = old_state.attributes.get(key), new_state.attributes.get(key)
        if not isinstance(old, (int, float)) or not isinstance(new, (int, float)) or old != new:
            return False
    return True


def _is_home_zone(state: State) -> bool:
    return state.entity_id == "zone.home"


def _find_zone_by_name(hass: HomeAssistant, name: str) -> State | None:
    """Return the zone State whose entity_id or name matches *name*.

    HA stores zone.home with state "home" (special-cased).  Other zones are
    matched by object_id first (zone.<name>, then zone.<name_underscored>),
    then by State.name so renamed zones ("My Work" → zone.my_work) resolve
    correctly even without an explicit friendly_name attribute.
    """
    # Fast path 1: direct object_id match ("home" → zone.home).
    direct = hass.states.get(f"zone.{name}")
    if direct is not None:
        return direct

    # Fast path 2: slugified name ("My Work" → zone.my_work).
    direct2 = hass.states.get(f"zone.{name.lower().replace(' ', '_')}")
    if direct2 is not None:
        return direct2

    # Slow path: scan all zones comparing State.name (which reflects the
    # configured friendly_name or the humanised object_id when none is set).
    name_lower = name.lower()
    for zone_state in hass.states.async_all("zone"):
        if zone_state.name.lower() == name_lower:
            return zone_state
    return None


def _resolve_coords(
    state: State, hass: HomeAssistant
) -> tuple[tuple[float, float, float | None], bool] | tuple[None, bool]:
    """Return ((lat, lon, accuracy), from_zone_fallback) for *state*.

    HA 2026.7 removed lat/lon attributes from person/device_tracker entities
    whose location comes from a presence scanner (WiFi/BT).  Those entities
    carry only a zone-name state (e.g. "home", "work").  When _get_coords()
    finds no coordinates, look up the matching zone entity and use its
    centre + radius as a coarse fix so the pair stays valid.

    Returns a 2-tuple so callers know whether the accuracy value came from a
    zone radius (and should skip the accuracy filter) rather than a GPS fix.
    """
    coords = _get_coords(state)
    if coords is not None:
        return coords, False

    # Zone entities never need this fallback — they always carry lat/lon.
    if _is_zone(state):
        return None, False

    zone_state = state.state
    if zone_state in ("not_home", STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None, False

    fallback = _find_zone_by_name(hass, zone_state)
    if fallback is None:
        _LOGGER.debug(
            "entity_distance: zone fallback for %s — no zone found for state '%s'",
            state.entity_id,
            zone_state,
        )
        return None, False

    coords = _get_coords(fallback)
    if coords is None:
        return None, False

    lat, lon, _ = coords
    try:
        radius = float(fallback.attributes["radius"])
    except (KeyError, TypeError, ValueError):
        radius = None

    _LOGGER.debug(
        "entity_distance: zone fallback for %s — using %s (lat=%.4f lon=%.4f radius=%s)",
        state.entity_id,
        fallback.entity_id,
        lat,
        lon,
        f"{radius:.0f}m" if radius is not None else "none",
    )
    return (lat, lon, radius), True


def _get_coords(state: State) -> tuple[float, float, float | None] | None:
    attrs = state.attributes

    lat: float | None = None
    lon: float | None = None
    accuracy: float | None = None

    loc = attrs.get("location")
    if isinstance(loc, (list, tuple)) and len(loc) >= 2:
        try:
            lat, lon = float(loc[0]), float(loc[1])
        except (TypeError, ValueError):
            lat = lon = None

    if lat is None:
        try:
            lat = float(attrs["latitude"])
            lon = float(attrs["longitude"])
        except (KeyError, TypeError, ValueError):
            lat = lon = None

    if lat is None:
        try:
            parts = str(state.state).split(",")
            lat, lon = float(parts[0]), float(parts[1])
        except (IndexError, ValueError):
            lat = lon = None

    if lat is None or lon is None:
        _LOGGER.debug(
            "entity_distance: cannot extract coords from %s (state=%s)",
            state.entity_id,
            state.state,
        )
        return None

    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        _LOGGER.warning(
            "entity_distance: invalid coords for %s",
            state.entity_id,
        )
        return None

    try:
        accuracy = float(attrs["gps_accuracy"])
    except (KeyError, TypeError, ValueError):
        accuracy = None

    _LOGGER.debug(
        "entity_distance: coords resolved for %s — lat=%.2f lon=%.2f acc=%s",
        state.entity_id,
        lat,
        lon,
        f"{accuracy:.1f}m" if accuracy is not None else "none",
    )
    return lat, lon, accuracy


def _resolve_gps_source(state: State, hass: HomeAssistant) -> State:
    """For person entities, return the active source device tracker state.

    HA's person entity only copies lat/lon/gps_accuracy from the source device
    tracker — altitude, speed, course, vertical_accuracy are stripped. Reading
    them requires going to the source device tracker directly.

    Note: _resolve_coords (the coordinate path) reads lat/lon from the person
    entity directly — that's correct because HA does propagate lat/lon to person.
    Only GPS extras (altitude, speed, heading, vacc) need source resolution.

    Falls back to the original state if: not a person entity, no source
    attribute, source is not a string, or the source entity doesn't exist.
    """
    if state.domain != "person":
        return state
    source = state.attributes.get("source")
    if not isinstance(source, str):
        return state
    source_state = hass.states.get(source)
    return source_state if source_state is not None else state


def _extract_altitude(state: State) -> float | None:
    try:
        alt = float(state.attributes["altitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (ALTITUDE_MIN_M <= alt <= ALTITUDE_MAX_M):
        _LOGGER.debug(
            "entity_distance: altitude out of bounds for %s: %s",
            state.entity_id,
            alt,
        )
        return None
    # iOS/HA no-vertical-fix sentinel: a tracker with no vertical GPS fix reports
    # altitude 0.0 (CLLocation defaults to 0.0 on a 2D-only fix) alongside an
    # absent, non-positive, or garbage vertical_accuracy. A genuine sea-level fix
    # reports 0.0 WITH a real (strictly positive) vertical_accuracy, so it is kept.
    # _extract_vertical_accuracy returns None for the missing/out-of-range (incl.
    # negative and zero) cases; a reported 0.0 vacc is itself a no-fix tell (a real
    # GPS fix never has zero vertical uncertainty), so <= 0 is treated as untrustworthy.
    # Returning None lets the home-elevation fallback fire for an at-home device and
    # leaves altitude_delta_m unset otherwise, rather than poisoning it with a
    # phantom reading.
    #
    # Extended sentinel: an iOS device on a 2D-only fix may report a non-zero altitude
    # (e.g. 8.5 m) alongside vacc=0.0 — the alt==0.0 check above misses this case.
    # Read the raw vacc attribute directly so we can catch vacc=0.0 before
    # _extract_vertical_accuracy normalises it to None.
    try:
        raw_vacc = float(state.attributes.get("vertical_accuracy", -1.0))
    except (TypeError, ValueError):
        raw_vacc = -1.0
    if alt == 0.0 or raw_vacc == 0.0:
        vacc = _extract_vertical_accuracy(state)
        if vacc is None or vacc <= 0.0:
            _LOGGER.debug(
                "entity_distance: dropping altitude %s no-fix sentinel for %s "
                "(no trustworthy vertical_accuracy; raw_vacc=%s)",
                alt,
                state.entity_id,
                raw_vacc,
            )
            return None
    return alt


def _extract_speed(state: State) -> float | None:
    try:
        val = float(state.attributes["speed"])
    except (KeyError, TypeError, ValueError):
        return None
    # Raw value in the SOURCE's unit (m/s for Companion apps), converted to km/h by
    # _speed_kmh. Reject negatives (iOS -1 sentinel is blocked by HA schema, but
    # defensive). The generous raw bound only drops garbage; _speed_kmh caps the result.
    if not (0.0 <= val <= 1000.0):
        return None
    return val


def _extract_heading(state: State) -> float | None:
    """Return GPS course in degrees (0–360, clockwise from North)."""
    try:
        val = float(state.attributes["course"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= val <= 360.0):
        return None
    return val


def _extract_vertical_accuracy(state: State) -> float | None:
    try:
        val = float(state.attributes["vertical_accuracy"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 < val <= 10000.0):
        # 0.0 is physically impossible for a real GPS fix (zero vertical uncertainty)
        # and is used by some chipsets as a 2D-only-fix sentinel.
        return None
    return val


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _parse_aware(raw: object) -> datetime | None:
    """Parse a stored timestamp; None (never raise) when malformed, out of range or naive.

    Used for display-only restores, so a corrupt stamp must not reach the per-pair
    except in _async_load_state (which resets the whole pair) nor a timestamp sensor
    (which rejects naive datetimes).
    """
    try:
        parsed = dt_util.parse_datetime(str(raw))
    except ValueError:
        return None
    return parsed if parsed is not None and parsed.tzinfo is not None else None


def calc_bucket(distance_m: float, thresholds: dict[str, float]) -> str:
    for bucket, threshold in thresholds.items():
        if distance_m <= threshold:
            return bucket
    return BUCKET_VERY_FAR


class EntityDistanceCoordinator(DataUpdateCoordinator[GroupData]):
    # ponytail: push-only coordinator — update_interval=None, no async_refresh() callers.
    # _async_update_data is intentionally omitted; base class raises NotImplementedError
    # if called, which would surface any accidental pull-based usage immediately.

    # When state-change listening started (set in setup): a device with no position fix
    # since then has been silent at least that long.
    _listen_since: datetime | None = None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=None,
        )
        self._entry = entry
        self._unsub_listeners: list = []
        self._debouncer: Debouncer | None = None
        # Set True on teardown (HA stop or entry unload). Load-bearing: it
        # suppresses saves across the whole stopping→final_write→not_running→
        # stopped window — hass.is_stopping only covers stopping+final_write, so
        # _unloaded is what prevents a late debounced save hitting the torn-down
        # default executor (RuntimeError: Executor shutdown has been called).
        self._unloaded: bool = False

        data = {**entry.data, **entry.options}
        self._entities: list[str] = list(data.get(CONF_ENTITIES, []))
        self._debounce_s: float = data.get(CONF_DEBOUNCE_S, DEFAULT_DEBOUNCE_S)
        self._max_accuracy_m: float = data.get(CONF_MAX_ACCURACY_M, DEFAULT_MAX_ACCURACY_M)
        self._max_speed_kmh: float = data.get(CONF_MAX_SPEED_KMH, DEFAULT_MAX_SPEED_KMH)
        self._resync_silence_s: float = data.get(CONF_RESYNC_SILENCE_S, DEFAULT_RESYNC_SILENCE_S)
        self._resync_hold_s: float = data.get(CONF_RESYNC_HOLD_S, DEFAULT_RESYNC_HOLD_S)
        self._grace_window_s: float = data.get(CONF_GRACE_WINDOW_S, DEFAULT_GRACE_WINDOW_S)
        self._min_updates_reliable: int = data.get(
            CONF_MIN_UPDATES_RELIABLE, DEFAULT_MIN_UPDATES_RELIABLE
        )
        self._updates_window_s: float = data.get(CONF_UPDATES_WINDOW_S, DEFAULT_UPDATES_WINDOW_S)
        self._require_reliable: bool = data.get(CONF_REQUIRE_RELIABLE, DEFAULT_REQUIRE_RELIABLE)
        self._altitude_aligned_threshold_m: float = data.get(
            CONF_ALTITUDE_ALIGNED_THRESHOLD_M, DEFAULT_ALTITUDE_ALIGNED_THRESHOLD_M
        )
        self._max_vertical_accuracy_m: float = data.get(
            CONF_MAX_VERTICAL_ACCURACY_M, DEFAULT_MAX_VERTICAL_ACCURACY_M
        )
        self._bucket_thresholds: dict[str, float] = {
            BUCKET_VERY_NEAR: data.get(CONF_ZONE_VERY_NEAR_M, DEFAULT_ZONE_VERY_NEAR_M),
            BUCKET_NEAR: data.get(CONF_ZONE_NEAR_M, DEFAULT_ZONE_NEAR_M),
            BUCKET_MID: data.get(CONF_ZONE_MID_M, DEFAULT_ZONE_MID_M),
            BUCKET_FAR: data.get(CONF_ZONE_FAR_M, DEFAULT_ZONE_FAR_M),
        }
        # Derive entry/exit from the selected proximity zone — zones ARE the alert vocabulary.
        _zone_keys = [BUCKET_VERY_NEAR, BUCKET_NEAR, BUCKET_MID, BUCKET_FAR]
        _prox_zone = data.get(CONF_PROXIMITY_ZONE, DEFAULT_PROXIMITY_ZONE)
        if _prox_zone not in _zone_keys:
            _LOGGER.warning(
                "entity_distance: unrecognised proximity_zone %r — defaulting to %s",
                _prox_zone,
                _zone_keys[0],
            )
        _zone_idx = _zone_keys.index(_prox_zone) if _prox_zone in _zone_keys else 0
        self._proximity_zone: str = _zone_keys[_zone_idx]
        self._entry_threshold_m: float = self._bucket_thresholds[_zone_keys[_zone_idx]]
        self._exit_threshold_m: float = self._entry_threshold_m

        self._pair_states: dict[tuple[str, str], PairState] = {}
        for a, b in itertools.combinations(self._entities, 2):
            k = pair_key(a, b)
            self._pair_states[k] = PairState(entity_a_id=k[0], entity_b_id=k[1])

        # Reverse index: entity_id → list of pair keys it belongs to (O(1) lookup in state_changed)
        self._entity_to_pairs: dict[str, list[tuple[str, str]]] = {e: [] for e in self._entities}
        for k in self._pair_states:
            self._entity_to_pairs[k[0]].append(k)
            self._entity_to_pairs[k[1]].append(k)

        # Per-pair resync state
        self._resync_holding: dict[tuple[str, str], bool] = dict.fromkeys(self._pair_states, False)
        self._resync_hold_until: dict[tuple[str, str], datetime | None] = dict.fromkeys(
            self._pair_states
        )

        self._pending_updates: set[str] = set()
        # Subset with a position fix in the batch (a same-position re-send is not one).
        self._pending_fixes: set[str] = set()
        self._store: Store = Store(hass, 1, f"{DOMAIN}_group_state_{entry.entry_id}")

    @property
    def entities(self) -> list[str]:
        return self._entities

    @property
    def bucket_thresholds(self) -> dict[str, float]:
        return self._bucket_thresholds

    @property
    def updates_window_s(self) -> float:
        return self._updates_window_s

    @property
    def altitude_aligned_threshold_m(self) -> float:
        return self._altitude_aligned_threshold_m

    @property
    def proximity_threshold_m(self) -> float:
        """Entry distance threshold for the configured proximity zone."""
        return self._entry_threshold_m

    @property
    def settings_snapshot(self) -> dict[str, float | int | bool]:
        """All proximity / filter settings the coordinator was constructed with.
        Exposed so a diagnostic sensor can present them on the device card."""
        return {
            "proximity_zone": self._proximity_zone,
            "proximity_threshold_m": self._entry_threshold_m,
            "debounce_s": self._debounce_s,
            "max_accuracy_m": self._max_accuracy_m,
            "stationary_threshold_factor": STATIONARY_THRESHOLD_FACTOR,
            "stationary_threshold_min_m": STATIONARY_THRESHOLD_MIN_M,
            "max_speed_kmh": self._max_speed_kmh,
            "resync_silence_s": self._resync_silence_s,
            "resync_hold_s": self._resync_hold_s,
            "grace_window_s": self._grace_window_s,
            "min_updates_reliable": self._min_updates_reliable,
            "updates_window_s": self._updates_window_s,
            "require_reliable": self._require_reliable,
            "zone_very_near_m": self._bucket_thresholds[BUCKET_VERY_NEAR],
            "zone_near_m": self._bucket_thresholds[BUCKET_NEAR],
            "zone_mid_m": self._bucket_thresholds[BUCKET_MID],
            "zone_far_m": self._bucket_thresholds[BUCKET_FAR],
            "altitude_aligned_threshold_m": self._altitude_aligned_threshold_m,
            "max_vertical_accuracy_m": self._max_vertical_accuracy_m,
        }

    async def async_setup(self) -> None:
        await self._async_load_state()

        now = dt_util.now()
        for ps in self._pair_states.values():
            if ps.proximity_tracking_started is None:
                ps.proximity_tracking_started = now

        await self._async_save_state()

        self._debouncer = Debouncer(
            self.hass,
            _LOGGER,
            cooldown=self._debounce_s,
            immediate=False,
            function=self.async_recalculate,
        )

        self._listen_since = dt_util.now()
        unsub = async_track_state_change_event(self.hass, self._entities, self._async_state_changed)
        unsub_tick = async_track_time_interval(self.hass, self._async_tick, timedelta(minutes=1))
        self._unsub_listeners = [unsub, unsub_tick]
        # A full HA stop never unloads config entries, so async_unload() does not
        # run and the debouncer is never cancelled. Its pending loop.call_later
        # timer is a plain handle (not a cancel-on-shutdown HassJob), so HA's
        # task barriers don't drain it — a late async_recalculate could then save
        # after the event loop's default executor is torn down. Shut the
        # debouncer down on STOP so no late recalculate is ever scheduled.
        self._unsub_listeners.append(
            self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._async_on_hass_stop)
        )
        _LOGGER.debug("entity_distance: tracking %s", self._entities)

    @callback
    def _async_on_hass_stop(self, _event) -> None:
        self._unloaded = True
        if self._debouncer:
            self._debouncer.async_shutdown()

    @callback
    def async_unload(self) -> None:
        # Set before tearing down so any racing save no-ops. On a normal unload/
        # reload the explicit flush in async_unload_entry runs BEFORE this (while
        # _unloaded is still False), so the latest state is persisted first.
        self._unloaded = True
        for unsub in self._unsub_listeners:
            unsub()
        self._unsub_listeners.clear()
        if self._debouncer:
            self._debouncer.async_shutdown()
        _LOGGER.debug("entity_distance: unloaded coordinator for %s", self._entry.entry_id)

    @callback
    def _async_tick(self, _now: datetime) -> None:
        if self._debouncer is not None:
            self.hass.async_create_task(self._debouncer.async_call())

    @callback
    def _async_state_changed(self, event) -> None:
        if self._debouncer is None:
            return
        entity_id = event.data.get("entity_id")
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        _LOGGER.debug(
            "entity_distance: state change — %s: %s → %s",
            entity_id,
            old_state.state if old_state else "none",
            new_state.state if new_state else "none",
        )
        now = dt_util.now()
        # An unavailable/unknown transition is an arrival event (so last_update
        # advances), but it carries no usable fix — counting it toward
        # update_count would let a flapping device trip the reliability gate
        # without ever producing a valid distance. Filter at the bump site.
        new_state_str = new_state.state if new_state else None
        is_valid_arrival = new_state_str not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN)
        # A zone is a fixed point: attribute-only writes (HA re-adds every tracker to
        # zone.home's device_trackers list one by one at boot, ~40 writes) are not
        # updates. Only occupancy (state) changes move its Last Update and Update Count.
        # The pair is still recalculated (an edited zone moves its coordinates).
        zone_attr_only = (
            entity_id.startswith("zone.")
            and old_state is not None
            and old_state.state == new_state_str
        )
        if zone_attr_only:
            is_valid_arrival = False
        # Mark last_update and bump update counter for all pairs involving this
        # entity (O(1) via reverse index). Counters track valid raw arrivals,
        # decoupled from the calc-pair hold/skip logic — so users see
        # update_count and last_update move together for valid observations.
        # A same-position update (identical coordinates) is still an update and still
        # triggers a recalc (~0 delta, so direction settles), but it is not a position
        # fix for the speed clock: a tracker re-sending a stale location must not make the
        # later real displacement be divided by the short time since the re-send.
        is_fix = not _same_position(old_state, new_state)
        first_of_batch = entity_id not in self._pending_updates
        for k in self._entity_to_pairs.get(entity_id, []):
            ps = self._pair_states[k]
            if entity_id == ps.entity_a_id:
                if first_of_batch:
                    ps.prev_update_a = ps.last_pos_update_a
                if is_fix:
                    ps.last_pos_update_a = now
                if not zone_attr_only:
                    ps.last_update_a = now
                if is_valid_arrival:
                    ps.updates_a.append(now)
                    count_in_window(ps.updates_a, now, self._updates_window_s)
            else:
                if first_of_batch:
                    ps.prev_update_b = ps.last_pos_update_b
                if is_fix:
                    ps.last_pos_update_b = now
                if not zone_attr_only:
                    ps.last_update_b = now
                if is_valid_arrival:
                    ps.updates_b.append(now)
                    count_in_window(ps.updates_b, now, self._updates_window_s)
        self._pending_updates.add(entity_id)
        if is_fix:
            self._pending_fixes.add(entity_id)
        self.hass.async_create_task(self._debouncer.async_call())

    async def async_recalculate(self) -> None:
        # Skip entirely during teardown: no recompute, no sensor push, no save.
        # The save is what can hit the torn-down executor; guarding here also
        # avoids a pointless async_set_updated_data during shutdown.
        if self._unloaded or self.hass.is_stopping:
            return
        now = dt_util.now()
        pending = set(self._pending_updates)
        fixes = set(self._pending_fixes)
        self._pending_updates.clear()
        self._pending_fixes.clear()

        pair_states_out: dict[tuple[str, str], PairState] = {}

        for k, ps in self._pair_states.items():
            entity_a = ps.entity_a_id
            entity_b = ps.entity_b_id
            pair_states_out[k] = self._calc_pair(ps, entity_a, entity_b, now, pending, fixes)

        self._pair_states = pair_states_out

        # Compute group aggregates. A pair counts if it's valid, or within its
        # display grace window (using its last valid proximity/distance) — so a
        # brief blip on one pair doesn't drop it out of any/all aggregation.
        def _shown(ps: PairState) -> bool:
            return ps.data_valid or self.is_within_grace(ps, now)

        def _prox(ps: PairState) -> bool:
            return ps.proximity if ps.data_valid else ps.last_proximity

        shown_pairs = [
            ps for ps in self._pair_states.values() if _shown(ps) and ps.distance_m is not None
        ]
        min_dist: float | None = min((ps.distance_m for ps in shown_pairs), default=None)
        any_prox = any(_prox(ps) for ps in self._pair_states.values() if _shown(ps))
        all_prox = (
            bool(shown_pairs)
            and len(shown_pairs) == len(self._pair_states)
            and all(_prox(ps) for ps in shown_pairs)
        )

        group = GroupData(
            pairs=dict(self._pair_states),
            min_distance_m=min_dist,
            any_in_proximity=any_prox,
            all_in_proximity=all_prox,
        )
        self.async_set_updated_data(group)
        await self._async_save_state()
        # An update that arrived during the save above is lost otherwise: the Debouncer
        # drops a timer that fires while this call still holds its lock (always the case
        # with debounce 0), so it would wait for the next state change or 1-min tick
        # (observed 14 s stale distance at a zone exit). Re-arm it for the pending batch.
        # A timer armed mid-save may still be due: it would fire while the lock is
        # held and clear the request, so cancel it and arm a fresh one.
        if self._pending_updates and self._debouncer is not None:
            self._debouncer.async_cancel()
            await self._debouncer.async_call()

    def _speed_kmh(
        self,
        src: State,
        detector: SpeedUnitDetector,
        position: tuple[float, float, float | None] | None,
        now: datetime,
    ) -> float | None:
        """Tracker ``speed`` attribute converted to km/h, or None when the unit is unknown.

        HA gives ``speed`` no unit. Companion apps (mobile_app) document m/s; any other
        source's unit is learned from its own movement (see SpeedUnitDetector) and the
        value stays unknown until that is confident, rather than showing a wrongly
        labelled number.
        """
        raw = _extract_speed(src)
        if self._is_companion(src.entity_id):
            factor: float | None = 3.6
        else:
            if position is not None:
                detector.observe(position[0], position[1], position[2], now, raw)
            factor = detector.factor
        if raw is None or factor is None:
            return None
        kmh = raw * factor
        return kmh if kmh <= MAX_TRACKER_SPEED_KMH else None

    def _is_companion(self, entity_id: str) -> bool:
        try:
            entry = er.async_get(self.hass).async_get(entity_id)
        except Exception:  # noqa: BLE001 - registry unavailable (early setup / tests)
            return False
        return entry is not None and entry.platform == "mobile_app"

    def _calc_pair(
        self,
        ps: PairState,
        entity_a: str,
        entity_b: str,
        now: datetime,
        pending: set[str],
        fixes: set[str] | None = None,
    ) -> PairState:
        # fixes: pending entities with a real position fix (default: all of pending).
        if fixes is None:
            fixes = pending
        k = pair_key(entity_a, entity_b)
        state_a = self.hass.states.get(entity_a)
        state_b = self.hass.states.get(entity_b)

        _LOGGER.debug(
            "entity_distance: recalculate pair (%s, %s) — a=%s b=%s",
            entity_a,
            entity_b,
            state_a.state if state_a else "missing",
            state_b.state if state_b else "missing",
        )

        def _invalidate(reason: str) -> PairState:
            # If invalidated while in proximity, close the session to avoid crediting
            # unavailability window as proximity time on next valid observation.
            if ps.proximity and ps.proximity_since:
                elapsed = max(0.0, (now - ps.proximity_since).total_seconds())
                ps.proximity_duration_s += elapsed
                # Only credit today counters when the date rolled — same-day invalidation
                # must not double-count time already accumulated tick-by-tick.
                inv_date_rolled = ps.today_reset_date is None or ps.today_reset_date != now.date()
                if inv_date_rolled:
                    ps.today_proximity_seconds = 0.0
                    ps.today_zone_seconds = {}
                    ps.today_reset_date = now.date()
                    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                    midnight_utc = midnight.astimezone(UTC)
                    prox_since_utc = ps.proximity_since.astimezone(UTC)
                    pre_inv = max(0.0, (midnight_utc - prox_since_utc).total_seconds())
                    post_inv = max(0.0, elapsed - pre_inv)
                    ps.today_proximity_seconds += post_inv
                    if ps.last_bucket is not None and post_inv > 0:
                        ps.today_zone_seconds[ps.last_bucket] = (
                            ps.today_zone_seconds.get(ps.last_bucket, 0.0) + post_inv
                        )
                # same day: today counters already reflect prior ticks via _elapsed_s
            elif ps.today_reset_date != now.date():
                # ED-B4: invalid across midnight and not in proximity — roll the day here,
                # otherwise yesterday's totals stay shown as "today" until the entity recovers.
                ps.today_proximity_seconds = 0.0
                ps.today_zone_seconds = {}
                ps.today_reset_date = now.date()
            if ps.proximity:
                ps.last_seen_together = now
            ps.proximity = False
            ps.proximity_since = None
            ps.data_valid = False
            ps.last_error = reason
            ps.prev_calc_time = None
            ps.prev_distance_m = None
            # F3: a 1-tick blip (person flips not_home/unknown and back) while the pair
            # still has recent valid data to display must NOT wipe the direction streak —
            # otherwise every mid-drive zone-name oscillation restarts the N=2 hysteresis
            # from zero and approaching never latches. Preserve the candidate + the
            # last-fix baseline while inside the display grace window (distance_m present);
            # only reset when there is no prior data to carry (genuine cold/invalid state)
            # or the grace window has expired (K13: a baseline hours old would turn the
            # first fix after a long outage into a bogus tiny closing speed / 1440 min ETA).
            # stale_since is None on the first invalid tick, which is still in grace.
            if ps.distance_m is None or (
                ps.stale_since is not None and not self.is_within_grace(ps, now)
            ):
                ps.direction_candidate = None
                ps.direction_candidate_count = 0
                ps.direction_movers = frozenset()
                ps.last_fix_distance_m = None
                ps.last_fix_time = None
            # Display grace: if the pair had valid data, keep showing it (distance_m,
            # direction, etc. are intentionally NOT cleared above) for GRACE_WINDOW_S
            # before sensors report unknown. Display-only — data_valid stays False so
            # no proximity time is credited for the silent window. last_proximity is
            # NOT touched here — it holds the last valid on/off so grace-gated binary
            # sensors don't flip off on a blip.
            if ps.distance_m is not None and ps.stale_since is None:
                ps.stale_since = now
            # If a resync hold was active but has already expired, clear it now so
            # that the recovery tick does not see hold_just_expired=True and bypass
            # the N=2 direction hysteresis on the first fix after unavailability.
            hold_until = self._resync_hold_until.get(k)
            if self._resync_holding.get(k, False) and (hold_until is None or now >= hold_until):
                self._resync_holding[k] = False
                self._resync_hold_until[k] = None
            return ps

        if state_a is None or state_b is None:
            # Before HA is running, another integration may not have created its entity
            # yet (e.g. a car tracker loading after us): expected, so only debug.
            _LOGGER.log(
                logging.WARNING if self.hass.state is CoreState.running else logging.DEBUG,
                "entity_distance: pair (%s, %s) — entity not found",
                entity_a,
                entity_b,
            )
            return _invalidate("entity_not_found")

        if state_a.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) or state_b.state in (
            STATE_UNAVAILABLE,
            STATE_UNKNOWN,
        ):
            return _invalidate("entity_unavailable")

        coords_a, zone_fallback_a = _resolve_coords(state_a, self.hass)
        coords_b, zone_fallback_b = _resolve_coords(state_b, self.hass)

        if coords_a is None or coords_b is None:
            return _invalidate("coord_extraction_failed")

        lat_a, lon_a, acc_a = coords_a
        lat_b, lon_b, acc_b = coords_b

        # Treat zone-fallback coords like zone entities: skip accuracy filter.
        # Zone radius is the best accuracy estimate we have — filtering it out
        # would leave the pair permanently unknown when a person is home.
        is_zone_a = _is_zone(state_a) or zone_fallback_a
        is_zone_b = _is_zone(state_b) or zone_fallback_b

        if (
            not is_zone_a
            and acc_a is not None
            and self._max_accuracy_m > 0
            and acc_a > self._max_accuracy_m
        ):
            _LOGGER.debug(
                "entity_distance: accuracy filter rejected %s (acc=%.1fm > max=%.1fm)",
                entity_a,
                acc_a,
                self._max_accuracy_m,
            )
            return _invalidate("accuracy_filter_a")

        if (
            not is_zone_b
            and acc_b is not None
            and self._max_accuracy_m > 0
            and acc_b > self._max_accuracy_m
        ):
            _LOGGER.debug(
                "entity_distance: accuracy filter rejected %s (acc=%.1fm > max=%.1fm)",
                entity_b,
                acc_b,
                self._max_accuracy_m,
            )
            return _invalidate("accuracy_filter_b")

        dist_m = ha_distance(lat_a, lon_a, lat_b, lon_b)
        if dist_m is None or not (0 <= dist_m < float("inf")):
            _LOGGER.error(
                "entity_distance: ha_distance returned invalid value %r for pair (%s, %s)",
                dist_m,
                entity_a,
                entity_b,
            )
            return _invalidate("ha_distance_invalid")

        _LOGGER.debug(
            "entity_distance: pair (%s, %s) dist=%.1fm a_acc=%s b_acc=%s",
            entity_a,
            entity_b,
            dist_m,
            f"{acc_a:.1f}m" if acc_a is not None else "none",
            f"{acc_b:.1f}m" if acc_b is not None else "none",
        )

        # Noise budget = uncertainty of the DELTA |dist_now - dist_base|, which combines both
        # endpoints: the baseline's fixes (ps.accuracy_a/b, last tick's) and the current
        # fixes (acc_a/b). All four terms are correct error propagation — not a
        # double-count. Do not drop the ps.accuracy_* endpoints.
        # ponytail: linear sum is the conservative worst-case bound. Upgrade path if a real
        # teleport ever slips through: math.hypot(a,b,c,d) — quadrature is the
        # statistically-correct combination for independent GPS errors (~half the budget →
        # tighter gate). Not done now: no evidence the gate is too loose, and tighter risks
        # false-rejecting genuine bounce (correlated urban-canyon errors violate independence).
        noise_budget_m = (
            (ps.accuracy_a or 0.0) + (ps.accuracy_b or 0.0) + (acc_a or 0.0) + (acc_b or 0.0)
        )
        # A fixed scanner zone-fallback side cannot have moved, so its keepalive is not a fix:
        # with exactly one such side only the other (GPS) side counts (else delta=0 -> false
        # stationary + baseline/hysteresis reset). Both-GPS and both-fallback keep old rule.
        # A real zone.* side is a fixed point too: its occupancy changes and attribute-only
        # writes are not position fixes, so they must not re-run direction or re-stamp the
        # speed baseline (observed: a zone.home write gave a false stationary and a bogus
        # 7.6 km/h on the next real fix). An edited zone moves its coordinates (a real fix).
        _reported = {
            e
            for e, st in ((entity_a, state_a), (entity_b, state_b))
            if e in pending and (e in fixes or not _is_zone(st))
        }
        # Motion is timed by ARRIVAL, not calc: the distance is as of the newest arrival in
        # this batch. HA's Debouncer runs a fix that lands inside its cooldown up to
        # debounce_s early relative to one that starts a cooldown, so calc stamps made a
        # steady 8 s fix cadence (debounce 5 s) alternate 5/11 s intervals: 158/74 km/h
        # for a real 100. A batch with no arrival (timer tick, hold expiry) uses now.
        _fix_t = max(
            (
                t
                for e, lu, lp in (
                    (entity_a, ps.last_update_a, ps.last_pos_update_a),
                    (entity_b, ps.last_update_b, ps.last_pos_update_b),
                )
                if e in _reported
                for t in (lu, lp)
                if t is not None
            ),
            default=now,
        )
        # Previous arrival of each pending GPS-moving side. A zone side's previous update is
        # its last occupancy change, possibly hours old, and says nothing about how long the
        # moving device was silent.
        # A side with no position fix since boot (prev_update is transient) has been silent at
        # least since Entity Distance started listening: measure it from then. Measured from
        # the other device's last move instead, a flight landing looked impossible and the
        # pair stayed speed-filtered for hours (prod: 1824 km / 114 s → 57,000 km/h).
        # ponytail: _listen_since is None only in tests that call _calc_pair without setup;
        # its `is not None` guard is test-only. Dropping it means rewriting ~13 tests.
        _prev_arrivals = [
            pu or self._listen_since
            for pu, e, z in (
                (ps.prev_update_a, entity_a, is_zone_a),
                (ps.prev_update_b, entity_b, is_zone_b),
            )
            if (pu or self._listen_since) is not None and e in fixes and not z
        ]
        # K12: the baseline is the last point the pair distance MOVED beyond the noise budget
        # (speed_base_*), not the previous calc. prev_calc_time is re-stamped by every
        # fix-less 1-min tick and by every update of the other device, so a sparse real fix
        # (phone silent for minutes, then a 10 km jump) was divided by the seconds since
        # the last tick: implied ~1200 km/h for a real 60 km/h move → false `speed_filter`
        # rejection (and a teleport landing <5 s after a tick skipped the filter entirely).
        # ED-B13: a real zone.* side is a fixed point, so a person's teleport vs the zone
        # centre is a genuine measurement and is filtered. Only a scanner zone-fallback side
        # (no GPS, coordinates swap between GPS and zone centre) skips the filter.
        if (
            not zone_fallback_a
            and not zone_fallback_b
            and ps.speed_base_distance_m is not None
            and ps.speed_base_time is not None
            and self._max_speed_kmh > 0
            and abs(dist_m - ps.speed_base_distance_m) > noise_budget_m
        ):
            # The baseline is re-stamped by EITHER device moving the pair distance, so a
            # device that was silent and now reports is measured over its own silence
            # (its arrival before this batch), not the other device's last update.
            base_time = min([ps.speed_base_time, *_prev_arrivals])
            delta_s = max(0.0, (_fix_t - base_time).total_seconds())
            if delta_s >= 5.0:
                adjusted_delta_m = abs(dist_m - ps.speed_base_distance_m) - noise_budget_m
                implied_speed_kmh = adjusted_delta_m / delta_s * 3.6
                if implied_speed_kmh > self._max_speed_kmh:
                    _LOGGER.debug(
                        "entity_distance: speed filter rejected pair (%s, %s) — "
                        "%.1f km/h (raw %.1f km/h, noise_budget %.0fm) > max %.1f km/h",
                        entity_a,
                        entity_b,
                        implied_speed_kmh,
                        abs(dist_m - ps.speed_base_distance_m) / delta_s * 3.6,
                        noise_budget_m,
                        self._max_speed_kmh,
                    )
                    # The baseline is deliberately NOT advanced: while the bad state
                    # persists, each recalculation re-evaluates it against the growing
                    # elapsed time, so it is accepted only once it is physically plausible.
                    return _invalidate("speed_filter")

        direction: str | None = None
        closing_speed_kmh: float | None = None
        eta_minutes: float | None = None
        direction_teleport_rejected = False
        if zone_fallback_a != zone_fallback_b:
            has_new_fix = (entity_b if zone_fallback_a else entity_a) in _reported
        else:
            has_new_fix = bool(_reported)
        # F5: True once a real-fix delta spanned a physically meaningful interval
        # (>= DIRECTION_MIN_INTERVAL_S). Stays False on the first-ever fix (no baseline)
        # and on a too-short rapid-fix pair, and is reset to False on a held verdict — all
        # leave direction held and the baseline un-advanced so the interval accumulates to
        # the next fix.
        _fix_interval_ok = False
        _speed_unknown = False
        _hold_until = self._resync_hold_until.get(k)
        hold_just_expired = (
            self._resync_holding.get(k, False) and _hold_until is not None and now >= _hold_until
        )

        # ED-B12: with exactly one scanner zone-fallback side that side is a fixed point
        # (zone centre), so direction works against the other side's GPS. A change of the
        # fallback flags since the baseline (GPS <-> zone-centre coordinates looks like a
        # teleport) drops the baseline: no direction this tick, the next fix re-seeds it.
        _fallback = (zone_fallback_a, zone_fallback_b)
        _fallback_changed = _fallback != ps.last_fix_fallback
        if _fallback_changed:
            ps.last_fix_fallback = _fallback
            ps.last_fix_distance_m = None
            ps.last_fix_time = None
            ps.direction_candidate = None
            ps.direction_candidate_count = 0
            ps.direction_movers = frozenset()

        if (
            not (zone_fallback_a and zone_fallback_b)
            and ps.last_fix_distance_m is not None
            and ps.last_fix_time is not None
        ):
            # F1: delta is measured against the LAST REAL GPS FIX, not prev_* (which a
            # fix-less 1-min timer tick overwrites every minute). A sparse fix compared
            # against a seconds-old timer tick gave delta_s≈seconds for a minutes-long
            # real gap → implied speed inflated ~20× (observed 611 km/h) and the move
            # looked too small to leave stationary. Spanning the true inter-fix interval
            # fixes both the speed and the direction.
            delta_m = dist_m - ps.last_fix_distance_m
            # The pair distance only moves when the MOVING device reports, but last_fix_time
            # is re-stamped by a fix of EITHER device. A device silent for minutes whose
            # first fix follows the other one's ~0-delta fix would otherwise carry its whole
            # gap's displacement over a few seconds (observed 332 km/h for a real 26 km/h).
            # So the move is timed by the GPS side whose own new position changes the distance
            # most, from ITS fix in the baseline to ITS latest fix. A batch's newest arrival or
            # the oldest previous one (the K12 rule) mistimed mixed batches (debounce > 0): a
            # still partner's fix stretched a walker's 30 s to 60 s, a chatty partner's fix
            # 25 s after a sparse mover's stretched the mover's 60 s to 85 s.
            # Each GPS side's share of the change is divided by ITS OWN interval and the
            # rates are added: both moving no longer divides both moves by the chatty side's
            # short interval (90 + 50 km/h read 173 and tripped a 150 km/h max speed), and a
            # parked partner's GPS noise spread over its 60 s no longer stretches a walker's
            # 5 s step. The side with the fastest rate times the verdict window.
            # A move within the side's GPS accuracy (noise) is spread over at least the
            # verdict window: a chatty parked partner's 1-2 s jitter swung a walker 0-7 km/h.
            _base = ps.last_fix_sides
            # (rate m/s, own move m, span s, t1, t0, prev_update, accuracy, entity, moved) per
            # GPS side with a fix newer than the baseline's.
            _rates: list[tuple] = []
            if _base is not None:
                for e, pa, pb, t1, t0, pu, acc, fixed in (
                    (
                        entity_a,
                        (lat_a, lon_a),
                        _base[1][:2],
                        ps.last_pos_update_a,
                        _base[0][2],
                        ps.prev_update_a,
                        acc_a,
                        is_zone_a or zone_fallback_a,
                    ),
                    (
                        entity_b,
                        _base[0][:2],
                        (lat_b, lon_b),
                        ps.last_pos_update_b,
                        _base[1][2],
                        ps.prev_update_b,
                        acc_b,
                        is_zone_b or zone_fallback_b,
                    ),
                ):
                    # In this batch, or fixed after the baseline in a held window (its move is
                    # in the delta: timing it by the other side's span over-read 5x).
                    if fixed or t1 is None or (e not in fixes and t1 == t0):
                        continue
                    move = ha_distance(*pa, *pb) - ps.last_fix_distance_m
                    span = (t1 - (t0 or self._listen_since or ps.last_fix_time)).total_seconds()
                    moved = abs(move) >= (STATIONARY_THRESHOLD_MIN_M if acc is None else acc)
                    rate = move / max(span, DIRECTION_MIN_INTERVAL_S)
                    _rates.append((rate, move, span, t1, t0, pu, acc, e, moved))
            # The timing side's own fix interval; 0 when unknown (no sides, or the side's
            # first fix since a restart), which turns the C rule below off for that fix.
            _own_s = 0.0
            # The window comes from a side reporting now (a silent side's short last span
            # would keep it under DIRECTION_MIN_INTERVAL_S and never let it grow); one that
            # moved beyond its accuracy first, so a chatty partner's jitter does not time it.
            _now = [x for x in _rates if x[7] in fixes]
            _dom = max(_now, key=lambda x: (x[8], abs(x[0])), default=None)
            if _dom is not None:
                delta_s = _dom[2]
                _own_s = (_dom[3] - (_dom[5] or _dom[3])).total_seconds()
            else:
                # No GPS side has a new position (same-position re-send, edited zone).
                delta_s = (_fix_t - min([ps.last_fix_time, *_prev_arrivals])).total_seconds()
            delta_s = max(0.0, delta_s)
            # First fix of a device after a restart (prev_update is transient) while the
            # OTHER device already seeded the baseline: its silence is unknown, so the
            # displacement cannot be turned into a speed. Direction stays; speed/ETA unknown.
            # Also whenever the side is measured from the boot anchor (_listen_since), zone
            # pairs included: a flight landing read as an 815 km/h approach with a 1-min ETA.
            # ponytail: the _listen_since-is-None branch is test-only (see _prev_arrivals).
            _speed_unknown = any(
                e in fixes
                and not z
                and pu is None
                and (other is not None and not zo or self._listen_since is not None)
                for pu, e, z, other, zo in (
                    (ps.prev_update_a, entity_a, is_zone_a, ps.last_update_b, is_zone_b),
                    (ps.prev_update_b, entity_b, is_zone_b, ps.last_update_a, is_zone_a),
                )
            )
            # A side whose baseline stamp predates its first fix since boot (that first fix
            # was rejected, e.g. by the accuracy filter) is also measured from the boot
            # anchor: 872 km/h with a 2-min ETA after a landing.
            _speed_unknown = _speed_unknown or (
                self._listen_since is not None and any(x[4] is None for x in _rates)
            )

            # F5: ignore a too-short real-fix interval. Two genuine fixes a second or two
            # apart (rapid trackers / debounce=0) usually carry a GPS position jump that,
            # divided by the tiny interval, fabricates an impossible speed (observed
            # 510 km/h over a 1.9s pair). Below DIRECTION_MIN_INTERVAL_S we compute nothing
            # and (crucially) do NOT advance last_fix_* below, so the interval ACCUMULATES
            # until the next fix spans a physically meaningful window. Mirrors the sub-5s
            # floor the K12 speed/teleport filter above already applies.
            # Every side that moved in this batch must span it too: a 1-2 s tracker's step
            # waits for its interval to grow instead of being divided by a 5 s floor.
            _fix_interval_ok = delta_s >= DIRECTION_MIN_INTERVAL_S and all(
                x[2] >= DIRECTION_MIN_INTERVAL_S for x in _now if x[8]
            )

            if _fix_interval_ok:
                # Sum of the reporting sides' own rates (see _rates), plus any part of the
                # delta they do not explain (a side outside this batch, e.g. a stale
                # pre-flight position) over the window, so the teleport cap still sees it.
                _rate_ms = (
                    sum(x[0] if x[8] else x[1] / max(x[2], delta_s) for x in _rates)
                    + (delta_m - sum(x[1] for x in _rates)) / delta_s
                )
                implied_speed_kmh = abs(_rate_ms) * 3.6
                # ponytail: closing_speed uses distance-delta, not GPS speed+heading
                # vector projection. Vector approach needs tick-1 GPS speed/heading
                # (absent when stationary or missing on many trackers) plus fallback
                # to delta anyway — net complexity increase for marginal gain.
                # Use configured limit when set; fall back to DEFAULT_MAX_SPEED_KMH so
                # disabling the speed filter (max_speed_kmh=0) still rejects teleports
                # for direction computation on zone-vs-person pairs.
                direction_speed_cap = (
                    self._max_speed_kmh if self._max_speed_kmh > 0 else DEFAULT_MAX_SPEED_KMH
                )
                if implied_speed_kmh > direction_speed_cap:
                    direction_teleport_rejected = True

            # Only compute direction when a real GPS fix arrived for this pair, or when a
            # resync hold just expired. Fix-less timer ticks leave ps.direction untouched
            # (write gate below) so the last committed direction HOLDS between sparse fixes.
            if (
                _fix_interval_ok
                and not direction_teleport_rejected
                and (has_new_fix or hold_just_expired)
            ):
                # Per-tick stationary threshold: scale with the noise budget of this
                # specific pair of fixes. Two devices with acc=10m → budget=40m →
                # threshold=20m → 20m real movement registers. Two devices with acc=150m
                # → budget=600m → threshold=300m → noise absorbed honestly.
                # ps.accuracy_a/b may be stale if a resync hold just expired (hold path
                # returns early before writing accuracy). Fall back to current acc_a/b so
                # the first post-hold tick uses a full budget instead of old+new mix.
                # ponytail: ps.accuracy_* is the LAST tick's, which may postdate a held
                # (accumulating) baseline. Measured ~5 false commits/h in a varied-accuracy
                # sim; storing the baseline's own accuracy instead cost walkers 1-5 pts.
                # A scanner zone-fallback side is a fixed point: its zone radius is not
                # motion noise, so it contributes nothing to the budget.
                _cur_acc_a = None if zone_fallback_a else acc_a
                _cur_acc_b = None if zone_fallback_b else acc_b
                _prev_acc_a = ps.accuracy_a if ps.accuracy_a is not None else _cur_acc_a
                _prev_acc_b = ps.accuracy_b if ps.accuracy_b is not None else _cur_acc_b
                _tick_noise_budget = (
                    (_prev_acc_a or 0.0)
                    + (_prev_acc_b or 0.0)
                    + (_cur_acc_a or 0.0)
                    + (_cur_acc_b or 0.0)
                )
                _stationary_threshold = max(
                    STATIONARY_THRESHOLD_MIN_M,
                    _tick_noise_budget * STATIONARY_THRESHOLD_FACTOR,
                )
                # (last fix, previous fix) of each side whose fix last crossed the threshold.
                # Empty after a restart or reset: nothing is known about who moved.
                _movers = [
                    (lu, pu)
                    for e, lu, pu in (
                        (entity_a, ps.last_pos_update_a, ps.prev_update_a),
                        (entity_b, ps.last_pos_update_b, ps.prev_update_b),
                    )
                    if e in ps.direction_movers and lu is not None
                ]
                _mover_reported = bool(_reported & ps.direction_movers)
                # A crossing is credited to this batch, except when only the still side
                # reports while the mover's last fix was a sub-DIRECTION_MIN_INTERVAL_S
                # burst (skipped by F5, not yet in the baseline): that displacement is the
                # mover's, and crediting it to the still side over the still side's own
                # interval read a 50 km/h car as 8 km/h (ETA 121 min) and let the still
                # side's next fixes commit stationary. Hold instead; bounded by the max hold.
                # Only for a sparse mover: a 1-2 s tracker's normal cadence is not a burst
                # (held its stale approaching ~4 min after it parked and went silent).
                if abs(delta_m) >= _stationary_threshold and (
                    _mover_reported
                    or not any(
                        lu > ps.last_fix_time
                        and pu is not None
                        and (lu - pu).total_seconds() < DIRECTION_MIN_INTERVAL_S
                        and ps.direction_mover_window_s >= STATIONARY_CONFIRM_S
                        and (_fix_t - lu).total_seconds() < MOVER_HOLD_MAX_S
                        for lu, pu in _movers
                    )
                ):
                    direction = DIRECTION_APPROACHING if delta_m < 0 else DIRECTION_DIVERGING
                    # Movers: among the sides reporting now, the fastest plus any whose own move
                    # beats its GPS accuracy (the 15 m floor when it reports none); a parked
                    # partner's noise fix in the same batch is not one (its next fix alone then
                    # skipped the still-partner hold). Held sides are not credited: a parked
                    # partner's slow GPS drift often exceeds its accuracy.
                    ps.direction_movers = frozenset(
                        x[7] for x in _rates if x[7] in fixes and (x is _dom or x[8])
                    ) or frozenset(_reported)
                    ps.direction_mover_window_s = delta_s
                # Stationary needs a baseline >= STATIONARY_CONFIRM_S old and a delta below
                # half the threshold or the walking floor (15 m / 54 s), whichever is larger:
                # a slow sparse low-accuracy walker (84 m per 60 s fix vs a 100 m threshold)
                # otherwise committed stationary on every fix and never accumulated. The half
                # threshold keeps parked acc-65 noise from delaying stop detection, but not for
                # a delta in the committed direction spanning under 3 of the mover's own fix
                # intervals: a 3 km/h walker on acc 50 (~50 m per 60 s fix, thr/2 = 25-65 m)
                # otherwise read stationary on most fixes; chatty fixes keep the fast stop. A
                # fix from only the still side holds while the mover's last fix is younger
                # than 3x the interval of the crossing that made it the mover (capped): else
                # every still-partner fix wiped a sparse mover's first marginal move.
                elif abs(delta_m) < _stationary_threshold and (
                    hold_just_expired
                    or (
                        delta_s >= STATIONARY_CONFIRM_S
                        and abs(delta_m)
                        < max(
                            0.0
                            if ps.direction
                            == (DIRECTION_APPROACHING if delta_m < 0 else DIRECTION_DIVERGING)
                            and delta_s < 3 * _own_s
                            else _stationary_threshold / 2,
                            STATIONARY_THRESHOLD_MIN_M * delta_s / STATIONARY_CONFIRM_S,
                        )
                        and (
                            _mover_reported
                            or not any(
                                (_fix_t - lu).total_seconds()
                                < min(3 * ps.direction_mover_window_s, MOVER_HOLD_MAX_S)
                                for lu, _pu in _movers
                            )
                        )
                    )
                ):
                    direction = DIRECTION_STATIONARY
                else:
                    # Not enough evidence yet: frequent fixes (a baseline younger than
                    # STATIONARY_CONFIRM_S; a walker's 5 s step is below the threshold), a
                    # sub-threshold delta still above the walking floor, or a fix only from
                    # the side that was NOT moving while the mover's last fix is within 3x
                    # its crossing interval (at most MOVER_HOLD_MAX_S) or is an unconsumed
                    # burst fix. Hold the verdict and keep the baseline, so slow motion
                    # accumulates to the threshold.
                    _fix_interval_ok = False

                # Hysteresis: a CHANGE of direction (or any approaching/diverging while no
                # mover is known, e.g. a direction restored after a restart) needs 2
                # consecutive GPS fixes agreeing before committing; a crossing in the
                # committed direction commits at once. A single oscillating indoor-GPS tick
                # is suppressed to stationary. hold_just_expired is exempt — the resync
                # baseline recovery tick must commit direction immediately.
                # F2: an unambiguous move (|delta| ≥ CONFIDENT_MOVE_FACTOR × threshold)
                # commits on the first fix — a real drive should not wait for a 2nd fix
                # that sparse/jittery GPS may never deliver cleanly. The N=2 wait is kept
                # only for marginal near-threshold moves, which is exactly the indoor
                # oscillation case 0.4.6 targeted (±48m noise stays < the confident cutoff
                # for typical acc, so it is still suppressed). See direction_hysteresis.md.
                _confident_move = abs(delta_m) >= CONFIDENT_MOVE_FACTOR * _stationary_threshold
                # ponytail: N=2 confirms two same-direction raw verdicts but not net
                # displacement. Two correlated same-direction GPS drifts at a parked
                # arrival (each above threshold, below the confident cutoff) can reach
                # count==2 and commit a false approaching/diverging. Not observed in live
                # logs (alternation reset the counter); a fix (net-displacement gate from a
                # candidate-start anchor) touches the speed/teleport delta_m path, so
                # deferred until it actually reproduces. See direction_hysteresis.md.
                if (
                    direction in (DIRECTION_APPROACHING, DIRECTION_DIVERGING)
                    and (direction != ps.direction or not _movers)
                    and not hold_just_expired
                    and not _confident_move
                ):
                    if ps.direction_candidate == direction:
                        ps.direction_candidate_count += 1
                    else:
                        ps.direction_candidate = direction
                        ps.direction_candidate_count = 1
                    if ps.direction_candidate_count < 2:
                        direction = DIRECTION_STATIONARY
                elif direction is not None:
                    ps.direction_candidate = None
                    ps.direction_candidate_count = 0

                # F4: displayed closing speed is the raw delta rate. Subtracting the noise
                # budget read a 30 km/h drive as 2.4 km/h; the threshold + hysteresis
                # already keep noise from committing a move, and the held baseline gives
                # the delta a long enough window to be meaningful.
                if direction == DIRECTION_STATIONARY:
                    closing_speed_kmh = 0.0
                # Direction is the measured distance change; the rate can disagree when the
                # sides' fix intervals differ (a sparse walker's whole approach against a
                # chatty driver's 5 s retreat read "approaching 30 km/h" while separating at
                # 30). Then the speed is not known for this fix.
                elif not _speed_unknown and (direction == DIRECTION_APPROACHING) == (_rate_ms < 0):
                    closing_speed_kmh = abs(_rate_ms) * 3.6
                    # Below walking pace the ETA is GPS jitter divided by ~0 (observed
                    # 56 min at 0.2 km/h): leave it unknown. Approach Speed still shows.
                    if (
                        direction == DIRECTION_APPROACHING
                        and closing_speed_kmh >= ETA_MIN_SPEED_KMH
                    ):
                        closing_speed_m_per_s = closing_speed_kmh / 3.6
                        eta_minutes = dist_m / closing_speed_m_per_s / 60
                        eta_minutes = min(eta_minutes, 1440.0)

        # Both sides zone-based (e.g. everyone home) with no motion measured: the
        # pair is genuinely stationary relative to each other. Report stationary/0
        # instead of leaving direction unknown. Skipped when a teleport was rejected
        # (that intentionally leaves direction None for a fresh baseline next tick).
        if direction is None and not direction_teleport_rejected and is_zone_a and is_zone_b:
            direction = DIRECTION_STATIONARY
            closing_speed_kmh = 0.0
            ps.direction_candidate = None
            ps.direction_candidate_count = 0
            ps.direction_movers = frozenset()

        was_proximity = ps.proximity

        # Capture baseline distance/time before writing new values so C3 flush
        # and speed filter use the correct previous-tick values.
        prev_distance_m_snapshot = ps.prev_distance_m
        prev_calc_time_snapshot = ps.prev_calc_time

        ps.distance_m = dist_m
        ps.last_bucket = calc_bucket(dist_m, self._bucket_thresholds)
        ps.prev_distance_m = dist_m
        ps.prev_calc_time = now
        # K12: speed-filter baseline moves only on movement beyond the noise budget; a scanner
        # zone-fallback side makes the distance a centroid value, so drop the baseline.
        if zone_fallback_a or zone_fallback_b:
            ps.speed_base_distance_m = None
            ps.speed_base_time = None
        elif (
            ps.speed_base_distance_m is None
            or abs(dist_m - ps.speed_base_distance_m) > noise_budget_m
        ):
            ps.speed_base_distance_m = dist_m
            ps.speed_base_time = _fix_t
        elif (
            _arrivals := [
                lu
                for lu, st in ((ps.last_pos_update_a, state_a), (ps.last_pos_update_b, state_b))
                if not _is_zone(st)
            ]
        ) and None not in _arrivals:
            # Still within noise: the distance is confirmed unchanged as of the OLDER of
            # the devices' last arrivals (a real zone side's arrivals are occupancy changes, not position fixes, so it is left out).
            # A silent device keeps that stamp old (sparse fix case stays measurable over the
            # full gap); devices that keep reporting a still pair keep the baseline fresh, so
            # a later bogus jump is judged against minutes, not hours of stillness.
            ps.speed_base_time = max(ps.speed_base_time, min(_arrivals))
        # F1: advance the direction/speed baseline ONLY on a real fix (or hold expiry),
        # never on a fix-less timer tick — so the next fix's delta spans the true
        # inter-fix interval, not the seconds since the last timer tick.
        # F5: on a too-short real-fix interval, do NOT advance the baseline either — let
        # the interval accumulate so the NEXT fix spans a meaningful window. Always seed on
        # the first-ever fix (no baseline yet) and on a hold-expiry recovery tick.
        # Also on a first fix after a restart: its displacement spans an unknown silence and
        # must not be carried into the next (held, accumulating) window as motion.
        _seed_baseline = ps.last_fix_time is None or hold_just_expired or _speed_unknown
        if (has_new_fix and (_fix_interval_ok or _seed_baseline)) or hold_just_expired:
            ps.last_fix_distance_m = dist_m
            ps.last_fix_time = _fix_t
            ps.last_fix_sides = (
                (lat_a, lon_a, ps.last_pos_update_a),
                (lat_b, lon_b, ps.last_pos_update_b),
            )
        # Write direction/speed on exactly the ticks that carry a real verdict:
        #   - direction is not None: a meaningful compute happened (a real fix on an interval
        #     >= DIRECTION_MIN_INTERVAL_S that is not a held verdict; a good-interval
        #     hold-expiry commits here too). Covers the normal path and the "commit
        #     immediately" exemption.
        #   - direction_teleport_rejected: intentionally clears to None (fresh baseline next tick).
        #   - the fallback flags changed (GPS <-> scanner zone centre): no motion delta can be
        #     derived on that tick. Clear the stale verdict so a pair that arrives home does not
        #     DISPLAY a frozen "approaching / N km/h" for the whole dwell.
        # Deliberately NOT written on: a too-short rapid-fix pair (hold the last direction like a
        # timer tick — including a sub-5s hold-expiry, which must NOT clobber to None), a held
        # verdict (not enough evidence for stationary yet / still-partner hold), and a
        # fix-less timer tick. `hold_just_expired` is intentionally absent: a good-interval expiry
        # already has direction set (→ `direction is not None`); a sub-5s expiry must hold.
        if direction is not None or direction_teleport_rejected or _fallback_changed:
            ps.direction = direction
            ps.closing_speed_kmh = closing_speed_kmh
            ps.eta_minutes = eta_minutes
        # Don't store zone radius as GPS accuracy — it bleeds into noise_budget_m
        # on the first GPS tick after zone-fallback recovery and inflates the budget.
        ps.accuracy_a = None if zone_fallback_a else acc_a
        ps.accuracy_b = None if zone_fallback_b else acc_b
        # Zone-center baseline is unusable for speed/direction on next GPS tick —
        # null it so the first post-fallback tick doesn't compare GPS against zone centroid.
        # Also null after a direction teleport rejection so the next tick starts fresh
        # rather than comparing against the post-teleport position. last_fix_* is the
        # direction/speed baseline so it must be nulled on the same conditions as
        # prev_distance_m (keeps the hysteresis reset points in sync).
        if zone_fallback_a or zone_fallback_b or direction_teleport_rejected:
            ps.prev_distance_m = None
        # Both sides zone-centre: nothing to measure. With exactly one scanner side the
        # baseline is kept (fixed point; flag changes are handled up front).
        if (zone_fallback_a and zone_fallback_b) or direction_teleport_rejected:
            ps.last_fix_distance_m = None
            ps.last_fix_time = None
            ps.direction_candidate = None
            ps.direction_candidate_count = 0
            ps.direction_movers = frozenset()
        ps.data_valid = True
        ps.last_error = None
        ps.stale_since = None  # valid tick — exit any display grace window

        # GPS attributes — resolve person entities to their source device tracker so
        # altitude/speed/heading/vertical_accuracy are read from the tracker, not the
        # person entity (which strips these fields).
        src_a = _resolve_gps_source(state_a, self.hass)
        src_b = _resolve_gps_source(state_b, self.hass)

        alt_a = _extract_altitude(src_a)
        alt_b = _extract_altitude(src_b)
        home_a = alt_a is None and (state_a.state == "home" or _is_home_zone(state_a))
        home_b = alt_b is None and (state_b.state == "home" or _is_home_zone(state_b))
        if home_a or home_b:
            elev = self.hass.config.elevation
            if elev is not None:
                home_elev = float(elev)
                if ALTITUDE_MIN_M <= home_elev <= ALTITUDE_MAX_M:
                    if home_a:
                        alt_a = home_elev
                    if home_b:
                        alt_b = home_elev
        vacc_a = _extract_vertical_accuracy(src_a)
        vacc_b = _extract_vertical_accuracy(src_b)
        if self._max_vertical_accuracy_m > 0:
            if vacc_a is not None and vacc_a > self._max_vertical_accuracy_m and not home_a:
                _LOGGER.debug(
                    "entity_distance: suppressing altitude for %s — vacc %.1f m > limit %.1f m",
                    entity_a,
                    vacc_a,
                    self._max_vertical_accuracy_m,
                )
                alt_a = None
            if vacc_b is not None and vacc_b > self._max_vertical_accuracy_m and not home_b:
                _LOGGER.debug(
                    "entity_distance: suppressing altitude for %s — vacc %.1f m > limit %.1f m",
                    entity_b,
                    vacc_b,
                    self._max_vertical_accuracy_m,
                )
                alt_b = None
        ps.altitude_a_m = alt_a
        ps.altitude_b_m = alt_b
        ps.altitude_delta_m = (alt_b - alt_a) if (alt_a is not None and alt_b is not None) else None

        ps.speed_a_kmh = self._speed_kmh(
            src_a, ps.speed_det_a, None if is_zone_a else (lat_a, lon_a, acc_a), now
        )
        ps.speed_b_kmh = self._speed_kmh(
            src_b, ps.speed_det_b, None if is_zone_b else (lat_b, lon_b, acc_b), now
        )
        ps.heading_a_deg = _extract_heading(src_a)
        ps.heading_b_deg = _extract_heading(src_b)
        ps.vertical_accuracy_a_m = vacc_a
        ps.vertical_accuracy_b_m = vacc_b

        reliable = self.is_reliable(ps, now)

        # Resync silence — check before proximity transitions so hold returns early
        # without mutating ps.proximity, keeping the entry transition deferred to a
        # post-hold tick (so binary_sensor.in_proximity does not flap on/off).
        # Skip for true zone entities — a zone is a fixed point, not a reporting device: its
        # state only changes when occupancy changes, so hours of silence are normal and say
        # nothing about staleness; treating that as a resync condition causes a permanent loop.
        # Zone-fallback persons DO emit state_changed (scanner keepalives) so they
        # participate in staleness checking; use _is_zone() not the composite flag.
        # Exception: a scanner zone-fallback side paired with a GPS side is a fixed point, so
        # its keepalives say nothing about the pair and must not mask the GPS side's silence
        # (else a dead phone leaves the last direction/ETA frozen for hours).
        if self._resync_silence_s > 0:
            _fixed_a = zone_fallback_a and not (zone_fallback_b or _is_zone(state_b))
            _fixed_b = zone_fallback_b and not (zone_fallback_a or _is_zone(state_a))
            _check_a = not _is_zone(state_a) and not _fixed_a and ps.last_update_a is not None
            _check_b = not _is_zone(state_b) and not _fixed_b and ps.last_update_b is not None
            # Only fire when there is at least one trackable (non-zone) side
            # AND every trackable side is stale. A zone's last_update is not a liveness
            # signal (it only moves with occupancy), so it does not count as staleness.
            if _check_a or _check_b:
                a_stale = (
                    _check_a
                    and (
                        now - max(ps.last_update_a, ps.resync_ref_a or ps.last_update_a)
                    ).total_seconds()
                    >= self._resync_silence_s
                )
                b_stale = (
                    _check_b
                    and (
                        now - max(ps.last_update_b, ps.resync_ref_b or ps.last_update_b)
                    ).total_seconds()
                    >= self._resync_silence_s
                )
                all_trackable_stale = (not _check_a or a_stale) and (not _check_b or b_stale)
                if all_trackable_stale and not self._resync_holding.get(k, False):
                    self._resync_holding[k] = True
                    self._resync_hold_until[k] = now + timedelta(seconds=self._resync_hold_s)
                    _LOGGER.debug(
                        "entity_distance: resync silence detected for pair (%s, %s) — holding for %.0fs",
                        entity_a,
                        entity_b,
                        self._resync_hold_s,
                    )

        if self._resync_holding.get(k, False):
            hold_until = self._resync_hold_until.get(k)
            if hold_until and now < hold_until:
                _LOGGER.debug(
                    "entity_distance: in resync hold for pair (%s, %s) — freezing proximity state",
                    entity_a,
                    entity_b,
                )
                # FREEZE: leave ps.proximity / ps.proximity_since untouched so
                # binary_sensor.in_proximity does not flicker during GPS silence.
                # Credit today_proximity_seconds and today_zone_seconds for this
                # tick so hold windows don't create gaps in daily time totals.
                # Advance prev_distance_m/prev_calc_time to current values so the
                # expiry tick can compute direction (delta_m=0 if stationary, or
                # actual movement delta if pair moved during silence).
                # Speed filter: default MAX_SPEED_KMH=1000 makes false rejections
                # physically impossible. Users with very low max_speed_kmh and pairs
                # that genuinely move during GPS silence may see a one-tick invalidation.
                # Zone-bucket time runs regardless of proximity (as on a normal tick): a hold
                # on a pair not in proximity used to drop the slice into Today Unaccounted.
                # Not after midnight: the dict is still yesterday's; the first tick after
                # the hold resets it and credits midnight -> now.
                if prev_calc_time_snapshot is not None and ps.today_reset_date == now.date():
                    _hold_elapsed_s = max(0.0, (now - prev_calc_time_snapshot).total_seconds())
                    if ps.proximity:
                        ps.today_proximity_seconds += _hold_elapsed_s
                    # ponytail: distance_m always set before this block
                    _hold_bucket = calc_bucket(ps.distance_m, self._bucket_thresholds)
                    ps.today_zone_seconds[_hold_bucket] = (
                        ps.today_zone_seconds.get(_hold_bucket, 0.0) + _hold_elapsed_s
                    )
                ps.prev_calc_time = now
                # K15: not when the distance is a zone-centroid value (zone fallback) or a
                # rejected teleport — the null-out above must survive the hold. With one scanner
                # side the pre-hold last_fix_* baseline is kept as is (flags checked up front).
                if not (zone_fallback_a or zone_fallback_b or direction_teleport_rejected):
                    ps.prev_distance_m = dist_m
                    # F1: advance the direction baseline during hold too, so the expiry tick
                    # (hold_just_expired) can compute a delta (0 if stationary, or the real
                    # move during silence) instead of skipping direction for want of a
                    # baseline. Mirrors the prev_* advance above.
                    ps.last_fix_distance_m = dist_m
                    ps.last_fix_time = _fix_t
                    ps.last_fix_sides = (
                        (lat_a, lon_a, ps.last_pos_update_a),
                        (lat_b, lon_b, ps.last_pos_update_b),
                    )
                return ps
            # Hold expired — credit elapsed proximity time if session still open,
            # then advance proximity_since to now (fresh session start post-hold).
            if ps.proximity and ps.proximity_since:
                elapsed = max(0.0, (now - ps.proximity_since).total_seconds())
                ps.proximity_duration_s += elapsed
                hold_date_rolled = ps.today_reset_date is None or ps.today_reset_date != now.date()
                if hold_date_rolled:
                    ps.today_proximity_seconds = 0.0
                    ps.today_zone_seconds = {}
                    ps.today_reset_date = now.date()
                    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                    midnight_utc = midnight.astimezone(UTC)
                    prox_since_utc = ps.proximity_since.astimezone(UTC)
                    pre_hold = max(0.0, (midnight_utc - prox_since_utc).total_seconds())
                    post_hold = max(0.0, elapsed - pre_hold)
                    ps.today_proximity_seconds += post_hold
                    # ponytail: distance_m always set before this block
                    if post_hold > 0:
                        hold_bucket = calc_bucket(ps.distance_m, self._bucket_thresholds)
                        ps.today_zone_seconds[hold_bucket] = (
                            ps.today_zone_seconds.get(hold_bucket, 0.0) + post_hold
                        )
                else:
                    # Same-day expiry. In-hold ticks credited each active tick up to
                    # prev_calc_time_snapshot; credit from there (not hold_until) to now so
                    # the counters match proximity_duration_s, which spans the whole window.
                    # No snapshot (fresh start) -> fall back to hold_until.
                    if hold_until is not None:
                        gap_start = min(prev_calc_time_snapshot or hold_until, hold_until)
                        gap_s = max(0.0, (now - gap_start).total_seconds())
                        if gap_s > 0:
                            ps.today_proximity_seconds += gap_s
                            # ponytail: distance_m always set before this block
                            exp_bucket = calc_bucket(ps.distance_m, self._bucket_thresholds)
                            ps.today_zone_seconds[exp_bucket] = (
                                ps.today_zone_seconds.get(exp_bucket, 0.0) + gap_s
                            )
                # Advance proximity_since so the next EXIT does not re-count the hold window.
                ps.proximity_since = now
                # Null the snapshot so the _elapsed_s block below does not double-credit
                # the same window that gap_s / post_hold already credited above.
                prev_calc_time_snapshot = None
            self._resync_holding[k] = False
            self._resync_hold_until[k] = None
            # Re-arm the staleness clocks (hidden resync_ref_*, NOT last_update_*, which
            # must keep showing the real last arrival) only for non-zone sides so the hold
            # doesn't re-arm immediately.
            if not _is_zone(state_a):
                ps.resync_ref_a = now
            if not _is_zone(state_b):
                ps.resync_ref_b = now

        # Proximity transitions — after hold check so early-return doesn't leave
        # ps.proximity mutated while the sensor state has not yet been written.
        if not ps.proximity and dist_m <= self._entry_threshold_m:
            ps.proximity = True
            ps.proximity_since = now
            if ps.proximity_tracking_started is None:
                ps.proximity_tracking_started = now
        elif ps.proximity and dist_m > self._exit_threshold_m:
            ps.proximity = False
            if ps.proximity_since:
                ps.proximity_duration_s += max(0.0, (now - ps.proximity_since).total_seconds())
            ps.proximity_since = None

        if (
            self._require_reliable
            and not reliable
            and not (zone_fallback_a or zone_fallback_b)
            and not was_proximity
            and ps.proximity
        ):
            ps.proximity = False
            ps.proximity_since = None
            _LOGGER.debug(
                "entity_distance: proximity entry blocked for pair (%s, %s) — not yet reliable",
                entity_a,
                entity_b,
            )

        # Snapshot the settled proximity value on this valid tick so grace-gated
        # binary sensors can hold it (instead of the _invalidate-forced False)
        # during a later signal blip.
        ps.last_proximity = ps.proximity

        if ps.proximity:
            ps.last_seen_together = now

        # Daily reset with cross-midnight flush.
        # Zero daily counters first, then write the pre-midnight slice, so the
        # flush data is not overwritten by the reset (bug: previously zeroed after writing).
        # Use was_proximity and prev_distance_m_snapshot so flags/bucket reflect the
        # previous tick, not the current one.
        # Guard flush on original_reset_date (before overwrite) to avoid stale prev_calc_time
        # from a cross-day restart inflating today's counters.
        today = now.date()
        date_rolled = ps.today_reset_date != today
        original_reset_date = ps.today_reset_date
        if date_rolled:
            ps.today_proximity_seconds = 0.0
            ps.today_zone_seconds = {}
            ps.today_reset_date = today
            if prev_calc_time_snapshot is not None and original_reset_date is not None:
                midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                midnight_utc = midnight.astimezone(UTC)
                if was_proximity and ps.proximity_since is not None:
                    # Use proximity_since as start of the proximity slice so the
                    # full session since entry (not just last tick) is credited.
                    prox_since_utc = ps.proximity_since.astimezone(UTC)
                    prox_pre_midnight = max(0.0, (midnight_utc - prox_since_utc).total_seconds())
                    ps.proximity_duration_s += prox_pre_midnight
                    # Advance proximity_since to midnight so the EXIT handler on
                    # this tick does not re-count the pre-midnight interval.
                    ps.proximity_since = midnight
                # Pre-midnight zone seconds are yesterday's data — do NOT write to
                # today's today_zone_seconds (which was just zeroed). The post-midnight
                # slice is credited correctly by the _elapsed_s block below.

        # Accumulate today totals using the finalised proximity state (after reliability check).
        # When the date rolled, count only from midnight to now (post-midnight portion).
        _elapsed_s: float = 0.0
        if prev_calc_time_snapshot is not None:
            if date_rolled:
                midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                _elapsed_s = max(
                    0.0,
                    (now.astimezone(UTC) - midnight.astimezone(UTC)).total_seconds(),
                )
            else:
                _elapsed_s = max(0.0, (now - prev_calc_time_snapshot).total_seconds())
                if _elapsed_s < MIN_CALC_ELAPSED_S:
                    # ponytail: sub-0.1s slice dropped intentionally — prevents junk
                    # speed/direction from near-zero delta_s; today_proximity accuracy
                    # loss is negligible (<few seconds/day in normal operation).
                    _elapsed_s = 0.0

        if _elapsed_s > 0:
            # Bucket time accumulates regardless of proximity — sensors report
            # time-at-distance for each zone, not time-in-proximity-at-distance.
            # On EXIT tick, _elapsed_s covers time when pair was inside threshold —
            # use prev_distance_m_snapshot (the proximity-era distance) for the bucket.
            # ED-B5: on the ENTRY tick it covers the time before the pair got close, so
            # it takes the previous bucket too and is not proximity time (below).
            bucket_for_elapsed = calc_bucket(
                (
                    prev_distance_m_snapshot
                    if (was_proximity or ps.proximity) and prev_distance_m_snapshot is not None
                    else dist_m
                ),
                self._bucket_thresholds,
            )
            ps.today_zone_seconds[bucket_for_elapsed] = (
                ps.today_zone_seconds.get(bucket_for_elapsed, 0.0) + _elapsed_s
            )
            if was_proximity:
                ps.today_proximity_seconds += _elapsed_s

        return ps

    def is_reliable(self, ps: PairState, now: datetime | None = None) -> bool:
        """True when both sides have ≥ min_updates_reliable fixes in the last `_updates_window_s`.

        A zone is a fixed point whose state only changes with occupancy (its update
        counter is populated but says nothing about liveness), so a zone side is
        treated as always passing.
        """
        now = now or dt_util.utcnow()

        def _passes(entity_id: str, arrivals) -> bool:
            return (
                entity_id.startswith("zone.")
                or count_in_window(arrivals, now, self._updates_window_s)
                >= self._min_updates_reliable
            )

        return _passes(ps.entity_a_id, ps.updates_a) and _passes(ps.entity_b_id, ps.updates_b)

    def is_within_grace(self, ps: PairState, now: datetime) -> bool:
        """True when a stale pair should still display its last-known values.

        Display-only: the pair is invalid (data_valid False) but lost signal less
        than _grace_window_s ago, so sensors show the last value instead of unknown.
        """
        return (
            ps.stale_since is not None
            and (now - ps.stale_since).total_seconds() < self._grace_window_s
        )

    async def async_reset_proximity_duration(self) -> None:
        """Zero the cumulative proximity-duration total for every pair and start fresh.

        Resets only the lifetime proximity-duration accumulator (and its
        tracking anchor / proximity-rate baseline). Today/zone accumulators are
        left alone — they reset on their own at midnight.
        """
        now = dt_util.now()
        for ps in self._pair_states.values():
            ps.proximity_duration_s = 0.0
            ps.proximity_tracking_started = now
            # ProximityDurationSensor adds a live (now - proximity_since) delta
            # while in proximity, so re-anchor the open segment to now (not None,
            # which would drop the segment and lose credit on the next EXIT).
            if ps.proximity and ps.proximity_since is not None:
                ps.proximity_since = now
        # Persist immediately so the zeroed total survives a restart, then push
        # the new values to the sensors without running a full recalculate tick.
        await self._async_save_state()
        self.async_update_listeners()

    async def _async_save_state(self) -> None:
        # Defense-in-depth against writing during teardown. _unloaded covers the
        # whole stop sequence incl. not_running/stopped (where the executor is
        # gone); is_stopping covers final_write (which HA's own Store guard
        # misses). Do NOT drop _unloaded thinking is_stopping suffices.
        if self._unloaded or self.hass.is_stopping:
            return
        payload: dict = {}
        now = dt_util.now()
        for k, ps in self._pair_states.items():
            today = ps.today_reset_date
            payload[f"{k[0]}__{k[1]}"] = {
                "today_reset_date": today.isoformat() if today else None,
                "today_proximity_seconds": ps.today_proximity_seconds,
                "today_zone_seconds": ps.today_zone_seconds,
                "proximity_duration_s": ps.proximity_duration_s,
                "proximity_tracking_started": (
                    ps.proximity_tracking_started.isoformat()
                    if ps.proximity_tracking_started
                    else None
                ),
                "last_seen_together": (
                    ps.last_seen_together.isoformat() if ps.last_seen_together else None
                ),
                "proximity_since": (ps.proximity_since.isoformat() if ps.proximity_since else None),
                "prev_calc_time": (ps.prev_calc_time.isoformat() if ps.prev_calc_time else None),
                # When the display values below were last valid (not the save time, which
                # would hide hours of staleness): load skips them once older than grace.
                # Invalid pair: stale_since is the moment signal was lost.
                "display_valid_at": _iso(now if ps.data_valid else ps.stale_since),
                "last_update_a": _iso(ps.last_update_a or ps.restored_update_a),
                "last_update_b": _iso(ps.last_update_b or ps.restored_update_b),
                # Persist last-known display values so sensors show them immediately
                # after restart (inside a grace window) instead of unknown until the
                # first live tick rebuilds them.
                "distance_m": ps.distance_m,
                "direction": ps.direction,
                "closing_speed_kmh": ps.closing_speed_kmh,
                "eta_minutes": ps.eta_minutes,
                "last_proximity": ps.last_proximity,
                "altitude_a_m": ps.altitude_a_m,
                "altitude_b_m": ps.altitude_b_m,
                "altitude_delta_m": ps.altitude_delta_m,
                "last_bucket": (
                    calc_bucket(ps.distance_m, self._bucket_thresholds)
                    if ps.distance_m is not None
                    else None
                ),
            }
        await self._store.async_save(payload)

    async def _async_load_state(self) -> None:
        stored = await self._store.async_load()
        if not stored:
            return
        now_load = dt_util.now()
        today = now_load.date()
        for k, ps in self._pair_states.items():
            try:
                store_key = f"{k[0]}__{k[1]}"
                blob = stored.get(store_key)
                if not blob:
                    continue
                stored_date_str = blob.get("today_reset_date")
                if stored_date_str:
                    stored_date = date.fromisoformat(stored_date_str)
                    if stored_date == today:
                        ps.today_proximity_seconds = max(
                            0.0, float(blob.get("today_proximity_seconds", 0.0))
                        )
                        ps.today_zone_seconds = {
                            bk: max(0.0, float(bv))
                            for bk, bv in blob.get("today_zone_seconds", {}).items()
                            if isinstance(bv, (int, float))
                        }
                        ps.today_reset_date = stored_date
                last_seen_str = blob.get("last_seen_together")
                if last_seen_str:
                    ps.last_seen_together = datetime.fromisoformat(last_seen_str)
                ps.proximity_duration_s = float(blob.get("proximity_duration_s", 0.0))
                tracking_started_str = blob.get("proximity_tracking_started")
                if tracking_started_str:
                    ps.proximity_tracking_started = datetime.fromisoformat(tracking_started_str)
                proximity_since_str = blob.get("proximity_since")
                if proximity_since_str:
                    ps.proximity_since = datetime.fromisoformat(proximity_since_str)
                    ps.proximity = True
                    # Today's counters were accumulated tick by tick up to prev_calc_time,
                    # so only the restart gap after it is new for them.
                    prev_calc_time_str = blob.get("prev_calc_time")
                    gap_anchor = (
                        datetime.fromisoformat(prev_calc_time_str)
                        if prev_calc_time_str
                        else ps.proximity_since
                    )
                    # proximity_duration_s is only committed at exit / midnight / hold
                    # recovery (each moves proximity_since), so the open session since
                    # proximity_since is not in it yet: credit all of it, not only the
                    # restart gap (that lost the session so far, and the displayed total
                    # went backwards across a restart).
                    ps.proximity_duration_s += max(
                        0.0, (now_load - ps.proximity_since).total_seconds()
                    )
                    # Split at midnight: only post-midnight portion belongs to today.
                    # Route through UTC to avoid DST boundary errors.
                    midnight = now_load.replace(hour=0, minute=0, second=0, microsecond=0)
                    midnight_utc = midnight.astimezone(UTC)
                    gap_anchor_utc = gap_anchor.astimezone(UTC)
                    now_load_utc = now_load.astimezone(UTC)
                    today_anchor_utc = max(gap_anchor_utc, midnight_utc)
                    post_midnight_s = max(0.0, (now_load_utc - today_anchor_utc).total_seconds())
                    ps.today_reset_date = today
                    ps.today_proximity_seconds += post_midnight_s
                    # Credit zone bucket for the restart gap using persisted last_bucket.
                    last_bucket = blob.get("last_bucket")
                    if last_bucket is not None and post_midnight_s > 0:
                        ps.today_zone_seconds[last_bucket] = (
                            ps.today_zone_seconds.get(last_bucket, 0.0) + post_midnight_s
                        )
                    # Advance proximity_since to now_load so the next EXIT does not
                    # double-count the already-credited interval.
                    ps.proximity_since = now_load
                    # Set prev_calc_time to now_load so the first tick's date-rolled
                    # block does not try to flush a stale pre-restart prev_calc_time.
                    ps.prev_calc_time = now_load
                else:
                    prev_calc_time_str = blob.get("prev_calc_time")
                    if prev_calc_time_str:
                        ps.prev_calc_time = datetime.fromisoformat(prev_calc_time_str)
                # Restore last-known display values so sensors show them immediately.
                # prev_distance_m is intentionally NOT restored — the first live tick
                # rebuilds a clean motion baseline (avoids a false teleport from
                # comparing a stale distance against a near-zero delta_s).
                # Restored values enter the DISPLAY GRACE WINDOW (stale_since=now_load,
                # data_valid stays False) rather than being marked valid: if the source
                # is still offline at boot, the stale value is shown for at most
                # GRACE_WINDOW_S and then honestly goes unknown, instead of lingering
                # indefinitely until the first live tick. A good first tick clears it.
                # Values older than the grace window are not shown as current. Age =
                # display_valid_at; stores from 0.5.0-beta.1 only have saved_at (save time);
                # older stores have neither and keep the previous behaviour (stamped now_load).
                stamp = blob.get("display_valid_at", blob.get("saved_at"))
                unstamped = "display_valid_at" not in blob and "saved_at" not in blob
                valid_at = (
                    datetime.fromisoformat(stamp) if stamp else (now_load if unstamped else None)
                )
                display_too_old = not unstamped and (
                    valid_at is None or (now_load - valid_at).total_seconds() > self._grace_window_s
                )
                stored_distance = None if display_too_old else blob.get("distance_m")
                if stored_distance is not None:
                    ps.distance_m = float(stored_distance)
                    ps.last_bucket = blob.get("last_bucket")
                    ps.direction = blob.get("direction")
                    csk = blob.get("closing_speed_kmh")
                    ps.closing_speed_kmh = float(csk) if csk is not None else None
                    eta = blob.get("eta_minutes")
                    ps.eta_minutes = float(eta) if eta is not None else None
                    ps.last_proximity = bool(blob.get("last_proximity", False))
                    # Grace counts from when the values were last valid, so repeated
                    # restarts cannot keep re-extending the display of one old value.
                    ps.stale_since = valid_at
                    alt_a_raw = blob.get("altitude_a_m")
                    ps.altitude_a_m = float(alt_a_raw) if alt_a_raw is not None else None
                    alt_b_raw = blob.get("altitude_b_m")
                    ps.altitude_b_m = float(alt_b_raw) if alt_b_raw is not None else None
                    alt_d_raw = blob.get("altitude_delta_m")
                    ps.altitude_delta_m = float(alt_d_raw) if alt_d_raw is not None else None
                for side in ("a", "b"):
                    if lu := blob.get(f"last_update_{side}"):
                        setattr(ps, f"restored_update_{side}", _parse_aware(lu))
            except Exception:  # noqa: BLE001
                _LOGGER.warning(
                    "entity_distance: failed to restore persisted state for pair %s, starting fresh",
                    k,
                    exc_info=True,
                )
                # Reset to a clean state so corrupt data doesn't leave proximity=True
                # with a stale proximity_since that inflates counters on next EXIT.
                self._pair_states[k] = PairState(entity_a_id=k[0], entity_b_id=k[1])
