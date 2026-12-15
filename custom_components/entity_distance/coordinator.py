from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import itertools
import logging
import math
import statistics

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
    DIRECTION_STATIONARY,
    DOMAIN,
    ETA_MIN_SPEED_KMH,
    MAX_TRACKER_SPEED_KMH,
    MIN_CALC_ELAPSED_S,
    SLOPE_WINDOW_S,
    STATIONARY_THRESHOLD_FACTOR,
    STATIONARY_THRESHOLD_MIN_M,
    WINDOW_RATE_TRUST_FACTOR,
)
from .models import GroupData, PairState, SpeedUnitDetector, count_in_window, pair_key

_LOGGER = logging.getLogger(__name__)


def _is_zone(state: State) -> bool:
    return state.entity_id.startswith("zone.")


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


def _saved_fix(v: list) -> tuple[datetime, float, float, float | None] | None:
    """A stored [iso time, lat, lon, accuracy] fix; None when its time is unreadable."""
    t = _parse_aware(v[0])
    fix = (t, float(v[1]), float(v[2]), None if v[3] is None else float(v[3]))
    return fix if t is not None else None


def _pace(f0: tuple, f1: tuple) -> float:
    """Speed (m/s) needed from fix f0 to fix f1 ((time, lat, lon, accuracy) tuples)."""
    dt = (f1[0] - f0[0]).total_seconds()
    return (ha_distance(f0[1], f0[2], f1[1], f1[2]) or 0.0) / dt if dt > 0 else math.inf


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
        # Per-entity real fixes (arrival time, lat, lon, accuracy) for the slope window,
        # and entities whose latest fix broke Max speed (that fix, held). Transient.
        self._fixes: dict[str, list[tuple[datetime, float, float, float | None]]] = {}
        self._rejected: dict[str, tuple[datetime, float, float, float | None]] = {}
        # Entities whose window restarted after a silence (single fix counts as rate 0).
        self._resumed: set[str] = set()
        # GPS sides silent for resync_silence_s at the last recalculation (rate 0).
        self._silent: set[str] = set()
        # Position each entity had at setup (HA's restored pre-restart state): its first
        # arrival repeating it is HA's boot re-write, not a fix.
        self._restored: dict[str, tuple[float, float]] = {}
        # Each GPS entity's last accepted fix and its held rejected fix (or None), as saved
        # before the restart (seeds the slope window at setup).
        self._saved_fixes: dict[str, tuple[tuple, tuple | None]] = {}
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
        # Each GPS device's window starts from its last accepted fix before the restart, at
        # its real time (else the first real fix gives a rate over seconds). Older stores:
        # HA's restored position at the device's last update. At boot HA writes that
        # position once more; that re-write is not a fix. A position Max speed had
        # rejected stays rejected (it is not shown and is not the baseline).
        for e in self._entities:
            if e.startswith("zone."):
                continue
            st = self.hass.states.get(e)
            coords, fallback = _resolve_coords(st, self.hass) if st else (None, True)
            known = coords is not None and not fallback
            stamps = [
                ps.restored_update_a if ps.entity_a_id == e else ps.restored_update_b
                for ps in (self._pair_states[k] for k in self._entity_to_pairs[e])
            ]
            stamp = max(filter(None, stamps), default=None)
            if e in self._saved_fixes:
                fix, held = self._saved_fixes[e]
            elif known and stamp is not None:
                fix, held = (stamp, *coords), None
            else:
                if known:
                    self._restored[e] = coords[:2]
                continue
            self._fixes[e] = [fix]
            # A tracker not loaded yet writes its pre-restart position later: that write
            # is the re-write too.
            self._restored[e] = coords[:2] if known else (held or fix)[1:3]
            # The saved rejected fix (at its own time) stays rejected only if Max speed, as
            # set now, still rejects it.
            if held and self._max_speed_kmh > 0 and self._too_fast(fix, held):
                self._rejected[e] = held
            elif held:
                # Max speed now accepts it: it is the device's latest fix (after a silence,
                # the window starts again with it, as in _record_fix).
                if 0 < self._resync_silence_s <= (held[0] - fix[0]).total_seconds():
                    self._fixes[e] = [held]
                    self._resumed.add(e)
                else:
                    self._fixes[e].append(held)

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
        # HA's boot re-write of the restored position: an update (Last Update moves), but
        # not a new fix (the saved last fix already stands for it).
        rewrite = self._is_boot_rewrite(entity_id, new_state) if is_valid_arrival else False
        # Mark last_update and bump update counter for all pairs involving this
        # entity (O(1) via reverse index). Counters track valid raw arrivals,
        # decoupled from the calc-pair hold/skip logic — so users see
        # update_count and last_update move together for valid observations.
        for k in self._entity_to_pairs.get(entity_id, []):
            ps = self._pair_states[k]
            if entity_id == ps.entity_a_id:
                if not zone_attr_only:
                    ps.last_update_a = now
                if is_valid_arrival:
                    ps.updates_a.append(now)
                    count_in_window(ps.updates_a, now, self._updates_window_s)
            else:
                if not zone_attr_only:
                    ps.last_update_b = now
                if is_valid_arrival:
                    ps.updates_b.append(now)
                    count_in_window(ps.updates_b, now, self._updates_window_s)
        # Every valid arrival is a sample, a same-position re-send included.
        if is_valid_arrival and not rewrite and not entity_id.startswith("zone."):
            self._record_fix(entity_id, new_state, now)
        # The re-write and a fix Max speed rejected are not the device reporting: they
        # leave the shown motion alone.
        if not rewrite and entity_id not in self._rejected:
            self._pending_updates.add(entity_id)
        self.hass.async_create_task(self._debouncer.async_call())

    async def async_recalculate(self) -> None:
        # Skip entirely during teardown: no recompute, no sensor push, no save.
        # The save is what can hit the torn-down executor; guarding here also
        # avoids a pointless async_set_updated_data during shutdown.
        if self._unloaded or self.hass.is_stopping:
            return
        now = dt_util.now()
        pending = set(self._pending_updates)
        self._pending_updates.clear()
        # A GPS side that has just gone silent (GPS silence + freeze) is recalculated on the
        # tick too (its rate is now 0): no partner or zone update may come to do it.
        silent = {e for e in self._fixes if self._is_silent(e, now)}
        pending |= silent - self._silent
        self._silent = silent

        pair_states_out: dict[tuple[str, str], PairState] = {}

        for k, ps in self._pair_states.items():
            entity_a = ps.entity_a_id
            entity_b = ps.entity_b_id
            pair_states_out[k] = self._calc_pair(ps, entity_a, entity_b, now, pending)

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

    def _record_fix(self, entity_id: str, state: State, now: datetime) -> None:
        """Add a real position fix (stamped at its arrival) to the entity's slope window.

        A scanner zone-centre position is a fixed point: it wipes the window. A fix over
        max accuracy is left out. A fix further from the entity's last accepted fix than
        Max speed allows (beyond both GPS accuracies) is rejected and marks the entity: it
        is ignored and its pairs use the entity's last accepted fix until a plausible fix
        arrives (judged over its own silence). A fix after the device was silent for
        resync_silence_s starts the window again: the device was treated as stopped, and
        a rate across that gap is an average over hours (a flight), not its motion now.
        """
        coords, fallback = _resolve_coords(state, self.hass)
        h = self._fixes.setdefault(entity_id, [])
        if coords is None:
            # No position (a GPS dropout): not a fix; the list and any rejection stand.
            return
        if fallback:
            h.clear()
            self._rejected.pop(entity_id, None)
            self._resumed.discard(entity_id)
            return
        lat, lon, acc = coords
        if acc is not None and 0 < self._max_accuracy_m < acc:
            # The latest fix is this one (the pair shows invalid), not a rejected one.
            self._rejected.pop(entity_id, None)
            return
        fix = (now, lat, lon, acc)
        held = self._rejected.pop(entity_id, None)
        if h and self._max_speed_kmh > 0:
            # The fix after a rejected one decides which of the two was wrong: when it is
            # nearer (in speed) to the rejected fix, that fix is plausible from the one
            # before the last accepted fix, and this fix is plausible from it, the last
            # accepted fix was the bad one (e.g. a
            # stale low-accuracy fix): the rejected fix takes its place.
            if (
                held
                and len(h) > 1
                and _pace(held, fix) < _pace(h[-1], fix)
                and not self._too_fast(h[-2], held)
                and not self._too_fast(held, fix)
            ):
                h[-1] = held
            if self._too_fast(h[-1], fix):
                self._rejected[entity_id] = fix
                return
        self._resumed.discard(entity_id)
        if h and 0 < self._resync_silence_s <= (now - h[-1][0]).total_seconds():
            h.clear()
            self._resumed.add(entity_id)
        h.append(fix)
        # Keep the last SLOPE_WINDOW_S of fixes plus the one just before them.
        while len(h) > 2 and (now - h[1][0]).total_seconds() > SLOPE_WINDOW_S:
            h.pop(0)

    def _is_boot_rewrite(self, entity_id: str, state: State) -> bool:
        """The entity's first arrival after setup repeats its restored position."""
        restored = self._restored.pop(entity_id, None)
        if restored is None:
            return False
        coords, fallback = _resolve_coords(state, self.hass)
        return coords is not None and not fallback and coords[:2] == restored

    def _too_fast(self, f0: tuple, f1: tuple) -> bool:
        """f0 -> f1 is further than Max speed allows, beyond both GPS accuracies."""
        jump = ha_distance(f0[1], f0[2], f1[1], f1[2])
        allowed = self._max_speed_kmh / 3.6 * (f1[0] - f0[0]).total_seconds()
        return jump is not None and jump - (f0[3] or 0.0) - (f1[3] or 0.0) > allowed

    def _is_silent(self, entity_id: str, now: datetime) -> bool:
        """No fix for GPS silence + freeze (silence 0 = off): no longer known to move."""
        h = self._fixes.get(entity_id)
        quiet = self._resync_silence_s + self._resync_hold_s
        return bool(h) and self._resync_silence_s > 0 and (now - h[-1][0]).total_seconds() >= quiet

    def _side_rate(
        self, entity_id: str, lat: float, lon: float, now: datetime
    ) -> tuple[float, float] | None:
        """(slope, noise) in m/s of the distance from this entity's own fixes to (lat, lon).

        Least-squares slope, each fix at its arrival time. Noise = the slope GPS error
        alone could fake: max(15 m, 2 x mean accuracy) over the span. The fixes of the
        last SLOPE_WINDOW_S alone are used when they show a clear move (rate at least
        WINDOW_RATE_TRUST_FACTOR x their own noise line); otherwise the older fix before
        them is included, so a sparse tracker spans its own gap. (0, 0) when silent for
        GPS silence + freeze and for the single fix after such a silence (treated as stopped).
        None with fewer than 2 fixes (first fix since restart or since a zone-centre
        position) or no time span.
        """
        h = self._fixes.get(entity_id) or []
        if self._is_silent(entity_id, now) or (len(h) == 1 and entity_id in self._resumed):
            return 0.0, 0.0
        ts = [(x[0] - h[-1][0]).total_seconds() for x in h]
        ds = [ha_distance(x[1], x[2], lat, lon) for x in h]
        if len(h) < 2 or ts[0] >= 0 or None in ds:
            return None

        def fit(i: int) -> tuple[float, float]:
            acc = statistics.fmean(x[3] or 0.0 for x in h[i:])
            noise_m = max(STATIONARY_THRESHOLD_MIN_M, STATIONARY_THRESHOLD_FACTOR * acc)
            return statistics.linear_regression(ts[i:], ds[i:]).slope, noise_m / -ts[i]

        # The window is the side's own (the SLOPE_WINDOW_S before its latest fix, as kept
        # by _record_fix), so its rate does not change with the time it is read at.
        if -ts[0] > SLOPE_WINDOW_S and len(h) > 2 and ts[1] < 0:
            rate = fit(1)
            if abs(rate[0]) >= WINDOW_RATE_TRUST_FACTOR * rate[1]:
                return rate
        return fit(0)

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
    ) -> PairState:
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
            # Display grace: if the pair had valid data, keep showing it (distance_m,
            # direction, etc. are intentionally NOT cleared above) for GRACE_WINDOW_S
            # before sensors report unknown. Display-only — data_valid stays False so
            # no proximity time is credited for the silent window. last_proximity is
            # NOT touched here — it holds the last valid on/off so grace-gated binary
            # sensors don't flip off on a blip.
            if ps.distance_m is not None and ps.stale_since is None:
                ps.stale_since = now
            # If a resync hold was active but has already expired, clear it now.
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

        # A fix rejected by Max speed is ignored for that device only: its last accepted
        # fix stands in, and the pair goes on with the partner's updates as usual.
        if entity_a in self._rejected:
            coords_a = self._fixes[entity_a][-1][1:]
        if entity_b in self._rejected:
            coords_b = self._fixes[entity_b][-1][1:]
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

        direction: str | None = None
        closing_speed_kmh: float | None = None
        eta_minutes: float | None = None
        # Direction / Approach Speed / ETA: one estimator. Each GPS side's rate is the
        # least-squares slope of the distance from its own recent fixes to the other side's
        # current position; zones and scanner zone-centre sides are fixed (rate 0). The pair
        # rate is their sum. A side that did not report keeps its rate, so a parked
        # partner's fix adds only its own ~0 slope and never resets the mover's motion.
        if is_zone_a and is_zone_b:
            direction = DIRECTION_STATIONARY
            closing_speed_kmh = 0.0
        elif {entity_a, entity_b} & pending:
            sides = [
                (e, self._side_rate(e, la, lo, now))
                for e, z, la, lo in (
                    (entity_a, is_zone_a, lat_b, lon_b),
                    (entity_b, is_zone_b, lat_a, lon_a),
                )
                if not z
            ]
            rates = [r for _, r in sides if r is not None]
            reported = [
                e
                for e, st in ((entity_a, state_a), (entity_b, state_b))
                if e in pending and not _is_zone(st)
            ]
            if any(r is None and e in pending for e, r in sides) or (not rates and reported):
                # A GPS side reporting with no rate yet (first fix since restart or since a
                # zone-centre position): its motion is unknown, so speed/ETA are too;
                # direction kept. A partner's update counts that side as rate 0 (one fix:
                # not known to move), so a mover's rate still shows against it. A device that
                # at its zone centre (fixed) reporting against such a side: motion unknown too.
                ps.closing_speed_kmh = ps.eta_minutes = None
            elif rates:
                # A side counts only when its own rate clears its own noise line, so a
                # parked partner's noisy burst adds neither rate nor noise to the mover's.
                rates = [r for r in rates if abs(r[0]) >= r[1]]
                rate = sum(r[0] for r in rates)
                # Still: inside the GPS noise line, or slower than ETA_MIN_SPEED_KMH (1 km/h,
                # under any walking pace: drift, not travel).
                noise = max(math.hypot(*(r[1] for r in rates)), ETA_MIN_SPEED_KMH / 3.6)
                if abs(rate) < noise:
                    direction = DIRECTION_STATIONARY
                    closing_speed_kmh = 0.0
                else:
                    direction = DIRECTION_APPROACHING if rate < 0 else DIRECTION_DIVERGING
                    closing_speed_kmh = abs(rate) * 3.6
                    if direction == DIRECTION_APPROACHING:
                        eta_minutes = min(dist_m / abs(rate) / 60, 1440.0)

        was_proximity = ps.proximity

        # Capture baseline distance/time before writing new values so C3 flush
        # and speed filter use the correct previous-tick values.
        prev_distance_m_snapshot = ps.prev_distance_m
        prev_calc_time_snapshot = ps.prev_calc_time

        ps.distance_m = dist_m
        ps.last_bucket = calc_bucket(dist_m, self._bucket_thresholds)
        ps.prev_distance_m = dist_m
        ps.prev_calc_time = now
        if direction is not None:
            ps.direction = direction
            ps.closing_speed_kmh = closing_speed_kmh
            ps.eta_minutes = eta_minutes
        ps.accuracy_a = None if zone_fallback_a else acc_a
        ps.accuracy_b = None if zone_fallback_b else acc_b
        if zone_fallback_a or zone_fallback_b:
            ps.prev_distance_m = None
        ps.data_valid = True
        ps.last_error = None
        ps.stale_since = None  # valid tick — exit any display grace window

        # GPS attributes — resolve person entities to their source device tracker so
        # altitude/speed/heading/vertical_accuracy are read from the tracker, not the
        # person entity (which strips these fields).
        src_a = _resolve_gps_source(state_a, self.hass)
        src_b = _resolve_gps_source(state_b, self.hass)
        # A fix rejected by Max speed changes nothing: that side's GPS extras stay.
        rej_a, rej_b = entity_a in self._rejected, entity_b in self._rejected

        alt_a = ps.altitude_a_m if rej_a else _extract_altitude(src_a)
        alt_b = ps.altitude_b_m if rej_b else _extract_altitude(src_b)
        home_a = not rej_a and alt_a is None and (state_a.state == "home" or _is_home_zone(state_a))
        home_b = not rej_b and alt_b is None and (state_b.state == "home" or _is_home_zone(state_b))
        if home_a or home_b:
            elev = self.hass.config.elevation
            if elev is not None:
                home_elev = float(elev)
                if ALTITUDE_MIN_M <= home_elev <= ALTITUDE_MAX_M:
                    if home_a:
                        alt_a = home_elev
                    if home_b:
                        alt_b = home_elev
        vacc_a = ps.vertical_accuracy_a_m if rej_a else _extract_vertical_accuracy(src_a)
        vacc_b = ps.vertical_accuracy_b_m if rej_b else _extract_vertical_accuracy(src_b)
        if self._max_vertical_accuracy_m > 0:
            if (
                vacc_a is not None
                and vacc_a > self._max_vertical_accuracy_m
                and not (home_a or rej_a)
            ):
                _LOGGER.debug(
                    "entity_distance: suppressing altitude for %s — vacc %.1f m > limit %.1f m",
                    entity_a,
                    vacc_a,
                    self._max_vertical_accuracy_m,
                )
                alt_a = None
            if (
                vacc_b is not None
                and vacc_b > self._max_vertical_accuracy_m
                and not (home_b or rej_b)
            ):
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

        if not rej_a:
            ps.speed_a_kmh = self._speed_kmh(
                src_a, ps.speed_det_a, None if is_zone_a else (lat_a, lon_a, acc_a), now
            )
            ps.heading_a_deg = _extract_heading(src_a)
        if not rej_b:
            ps.speed_b_kmh = self._speed_kmh(
                src_b, ps.speed_det_b, None if is_zone_b else (lat_b, lon_b, acc_b), now
            )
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
        all_trackable_stale = False
        if self._resync_silence_s > 0:
            _fixed_a = zone_fallback_a and not (zone_fallback_b or _is_zone(state_b))
            _fixed_b = zone_fallback_b and not (zone_fallback_a or _is_zone(state_a))
            # After a restart no live arrival exists yet: fall back to the restored stamp
            # (the device's real last update) so silence spanning the restart still counts.
            _lu_a = ps.last_update_a or ps.restored_update_a
            _lu_b = ps.last_update_b or ps.restored_update_b
            _check_a = not _is_zone(state_a) and not _fixed_a and _lu_a is not None
            _check_b = not _is_zone(state_b) and not _fixed_b and _lu_b is not None
            # Only fire when there is at least one trackable (non-zone) side
            # AND every trackable side is stale. A zone's last_update is not a liveness
            # signal (it only moves with occupancy), so it does not count as staleness.
            if _check_a or _check_b:
                a_stale = (
                    _check_a
                    and (now - max(_lu_a, ps.resync_ref_a or _lu_a)).total_seconds()
                    >= self._resync_silence_s
                )
                b_stale = (
                    _check_b
                    and (now - max(_lu_b, ps.resync_ref_b or _lu_b)).total_seconds()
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
                # Zone-bucket time runs regardless of proximity (as on a normal tick). Not
                # after midnight: the dict is still yesterday's; the first tick after the hold
                # resets it and credits midnight -> now.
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
                if not (zone_fallback_a or zone_fallback_b):
                    ps.prev_distance_m = dist_m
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
                    # ponytail: distance_m always set at line 638 before this block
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
                            # ponytail: distance_m always set at line 638 before this block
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
            # Still no update from any tracked device for GPS silence + freeze (e.g. a
            # restored direction with no fix since the restart): nothing is known to move.
            # A fix during the freeze keeps its own clock (not the freeze's).
            quiet_s = self._resync_silence_s + self._resync_hold_s
            if all_trackable_stale and all(
                (now - lu).total_seconds() >= quiet_s
                for chk, lu in ((_check_a, _lu_a), (_check_b, _lu_b))
                if chk
            ):
                ps.direction = DIRECTION_STATIONARY
                ps.closing_speed_kmh = 0.0
                ps.eta_minutes = None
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
        # Each GPS entity's last accepted fix (and its held rejected fix, at its own time).
        payload["_fixes"] = {
            e: [
                h[-1][0].isoformat(),
                *h[-1][1:],
                [r[0].isoformat(), *r[1:]] if (r := self._rejected.get(e)) else None,
            ]
            for e, h in self._fixes.items()
            if h
        }
        await self._store.async_save(payload)

    async def _async_load_state(self) -> None:
        stored = await self._store.async_load()
        if not stored:
            return
        for e, v in (stored.get("_fixes") or {}).items():
            try:
                fix = _saved_fix(v[:4])
                if fix is not None:
                    self._saved_fixes[e] = (fix, _saved_fix(v[4]) if v[4] else None)
            except (TypeError, ValueError, IndexError):
                continue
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
                    # Approach Speed and ETA are not restored: a pre-restart value is not
                    # live motion. They stay unknown until a rate exists again.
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
