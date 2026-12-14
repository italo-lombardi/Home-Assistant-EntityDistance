from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from statistics import median
from typing import TYPE_CHECKING

from homeassistant.util.location import distance as ha_distance

if TYPE_CHECKING:  # pragma: no cover
    from homeassistant.core import HomeAssistant, State

_HOME_ZONE_ENTITY_ID = "zone.home"


def _zone_match_value(entity_id: str, state: State) -> str:
    """Value to compare against the other side's tracker state for same-zone matching.

    Mirrors the logic in HA's device_tracker.entity (see
    homeassistant/components/device_tracker/legacy.py – async_update_listeners /
    _async_update_zone_state in core; search for STATE_HOME and zone.name handling).
    If HA changes how tracker states are derived from zone names, update here too.

      - zone.home → literal "home" (STATE_HOME)
      - any other zone → State.name (friendly_name, falls back to object_id)
      - non-zone entity → its raw state
    """
    if not entity_id.startswith("zone."):
        return state.state
    if entity_id == _HOME_ZONE_ENTITY_ID:
        return "home"
    # State.name returns the configured friendly_name, or object_id if unset.
    return state.name


_DOMAIN_PRIORITY: dict[str, int] = {
    "person": 0,
    "device_tracker": 1,
    "zone": 2,
    "sensor": 3,
}


def _entity_priority(entity_id: str) -> tuple[int, str]:
    domain = entity_id.split(".")[0]
    return (_DOMAIN_PRIORITY.get(domain, 99), entity_id)


def pair_key(a: str, b: str) -> tuple[str, str]:
    """Return a stable priority-ordered tuple key for an entity pair."""
    ordered = sorted([a, b], key=_entity_priority)
    return (ordered[0], ordered[1])


@dataclass
class SpeedUnitDetector:
    """Learn whether a tracker's raw ``speed`` attribute is m/s or km/h.

    HA defines no unit for a tracker's ``speed`` and every source picks its own
    (Companion apps send m/s). For a source we cannot identify, compare the reported
    speed with the speed implied by the tracker's own consecutive positions. The ratio
    ``implied / reported`` is ~1 for m/s and ~0.28 for km/h; straight-line distance
    under-estimates the path, so real ratios sit somewhat below those values, which is why
    the cut-offs are wide and the median is used. Knots (~0.51) and mph (~0.45) fall in
    the ambiguous band and stay undetected rather than being guessed.
    Transient (not persisted): re-learned after a restart while the tracker moves.
    """

    factor: float | None = None  # multiplier raw -> km/h; None until confident
    ratios: list[float] = field(default_factory=list)
    prev_lat: float | None = None
    prev_lon: float | None = None
    prev_time: datetime | None = None

    MIN_SAMPLES = 8
    MAX_SAMPLES = 30
    MS_MIN_MEDIAN = 0.55
    KMH_MAX_MEDIAN = 0.33

    def observe(
        self, lat: float, lon: float, acc: float | None, now: datetime, raw_speed: float | None
    ) -> None:
        if self.prev_lat == lat and self.prev_lon == lon:
            return  # no new position (timer tick or attribute-only update)
        if self.prev_time is not None and (now - self.prev_time).total_seconds() < 30.0:
            return  # keep the anchor until >= 30 s old, so fast reporters still yield samples
        prev_lat, prev_lon, prev_time = self.prev_lat, self.prev_lon, self.prev_time
        self.prev_lat, self.prev_lon, self.prev_time = lat, lon, now
        if (
            prev_lat is None
            or prev_lon is None
            or prev_time is None
            or raw_speed is None
            or raw_speed <= 0
            or (acc or 0.0) >= 100.0
        ):
            return
        dt = (now - prev_time).total_seconds()
        if dt > 900.0:
            return
        dist = ha_distance(prev_lat, prev_lon, lat, lon)
        if dist is None or dist < 200.0:
            return
        self.ratios.append(dist / dt / raw_speed)
        del self.ratios[: -self.MAX_SAMPLES]
        if len(self.ratios) >= self.MIN_SAMPLES:
            med = median(self.ratios)
            if med >= self.MS_MIN_MEDIAN:
                self.factor = 3.6
            elif med <= self.KMH_MAX_MEDIAN:
                self.factor = 1.0
            else:
                self.factor = None


@dataclass
class PairState:
    entity_a_id: str
    entity_b_id: str

    distance_m: float | None = None
    prev_distance_m: float | None = None
    prev_calc_time: datetime | None = None
    # Direction/speed baseline: distance + time of the LAST REAL GPS fix (not timer
    # ticks). prev_distance_m/prev_calc_time are rewritten every tick (incl. fix-less
    # 1-min timer ticks) for the speed/teleport filter and display grace, so using them
    # for direction compares a sparse fix against a ~seconds-old timer tick → false
    # stationary + inflated implied speed. These advance only on a real fix so the delta
    # spans the true inter-fix interval. Transient — not persisted; reset on restart.
    last_fix_distance_m: float | None = None
    last_fix_time: datetime | None = None
    # Each side's (lat, lon, last position arrival) in that baseline: the move is timed by
    # the side that made it, over its own interval. Transient.
    last_fix_sides: (
        tuple[tuple[float, float, datetime | None], tuple[float, float, datetime | None]] | None
    ) = None
    # Which sides were scanner zone-fallbacks (zone-centre coordinates) when the baseline
    # above was taken. A switch between GPS and zone-centre coordinates looks like a
    # teleport, so a flag change drops the baseline instead of producing a direction.
    last_fix_fallback: tuple[bool, bool] = (False, False)
    # Speed/teleport-filter baseline: distance + time of the last point where the pair
    # distance moved by MORE than the GPS noise budget. Timer ticks and sub-noise updates
    # (a stationary device jittering, or the OTHER device of the pair reporting while this
    # one is silent) never re-stamp it, so a sparse real fix is measured against the true
    # time since the pair last actually moved, not the seconds since the last tick/update.
    # Transient — not persisted; reset on restart and whenever a zone side is involved.
    speed_base_distance_m: float | None = None
    speed_base_time: datetime | None = None
    # Bucket of the last valid distance. Persisted so a cross-midnight _invalidate()
    # credits the correct zone even after distance_m may have been superseded.
    last_bucket: str | None = None

    direction: str | None = None
    closing_speed_kmh: float | None = None
    eta_minutes: float | None = None
    # Hysteresis: a change of direction must appear in 2 consecutive GPS fixes before
    # committing. Suppresses single-tick indoor GPS oscillation false positives.
    # Transient — not persisted to storage; resets to default on restart.
    direction_candidate: str | None = None
    direction_candidate_count: int = 0
    # Entities whose batch last crossed the threshold (committed a move or started a
    # candidate). A fix from only the other, still side holds their direction for a while
    # instead of committing stationary. Empty = unknown (restart/reset): N=2 applies even
    # in the committed direction. Transient.
    direction_movers: frozenset[str] = frozenset()
    # Interval (s) of the crossing that set direction_movers: the still-partner hold lasts
    # 3x this (capped at MOVER_HOLD_MAX_S). Only read while direction_movers is set.
    direction_mover_window_s: float = 0.0

    proximity: bool = False
    proximity_since: datetime | None = None
    proximity_duration_s: float = 0.0
    proximity_tracking_started: datetime | None = None
    last_seen_together: datetime | None = None
    # Last proximity value while the pair was valid. Read by binary sensors during
    # the display grace window so in_proximity holds its last on/off instead of
    # dropping to off the instant a fix is missed. Accrual never reads this.
    last_proximity: bool = False

    today_proximity_seconds: float = 0.0
    today_reset_date: date | None = None
    today_zone_seconds: dict[str, float] = field(default_factory=dict)

    altitude_a_m: float | None = None
    altitude_b_m: float | None = None
    altitude_delta_m: float | None = None
    # GPS attributes read directly from device tracker (via person source fallback for person entities).
    # Not persisted — ephemeral readings with no meaningful grace-window value.
    speed_a_kmh: float | None = None
    speed_det_a: SpeedUnitDetector = field(default_factory=SpeedUnitDetector)
    speed_det_b: SpeedUnitDetector = field(default_factory=SpeedUnitDetector)
    speed_b_kmh: float | None = None
    heading_a_deg: float | None = None
    heading_b_deg: float | None = None
    vertical_accuracy_a_m: float | None = None
    vertical_accuracy_b_m: float | None = None

    accuracy_a: float | None = None
    accuracy_b: float | None = None
    last_update_a: datetime | None = None
    last_update_b: datetime | None = None
    # Last Update restored from the store, shown only until the first live arrival.
    # Display-only: last_update_* stays None until a post-restart arrival because the
    # speed and resync logic read it as "reported since restart". Device trackers are
    # re-stamped at boot, so their own last_updated cannot be used instead.
    restored_update_a: datetime | None = None
    restored_update_b: datetime | None = None
    # Hidden resync re-arm clocks: stamped at hold expiry so the hold does not re-arm
    # immediately. Staleness = now - max(last_update, resync_ref). Kept apart from
    # last_update_* so the Last Update sensor never shows a synthetic arrival. Transient.
    resync_ref_a: datetime | None = None
    resync_ref_b: datetime | None = None
    # Position-fix arrivals (an update repeating exactly the previous coordinates is NOT one,
    # so a cloud tracker re-sending a stale location cannot restart the speed clock).
    # last_pos_update_* is the latest; prev_update_* the one before the current pending
    # batch (overwritten at event time, before the calc). Lets the speed filter measure a
    # silent device's first fix over its own silence. Transient.
    last_pos_update_a: datetime | None = None
    last_pos_update_b: datetime | None = None
    prev_update_a: datetime | None = None
    prev_update_b: datetime | None = None

    # Arrival times of valid observations per side (sliding "last N min" window).
    # Pruned by time on append and on read, so the size is bounded by the update
    # rate x updates_window_s. Transient, not persisted.
    updates_a: deque[datetime] = field(default_factory=deque)
    updates_b: deque[datetime] = field(default_factory=deque)

    data_valid: bool = False
    last_error: str | None = None
    # When the pair first went invalid while it had prior valid data. Drives the
    # display grace window (show last value instead of unknown). None when valid.
    stale_since: datetime | None = None


def count_in_window(arrivals: deque[datetime], now: datetime, window_s: float) -> int:
    """Drop arrivals `window_s` or more old, return how many remain."""
    while arrivals and (now - arrivals[0]).total_seconds() >= window_s:
        arrivals.popleft()
    return len(arrivals)


@dataclass
class GroupData:
    """Coordinator data for a group of entities (one or more pairs)."""

    pairs: dict[tuple[str, str], PairState] = field(default_factory=dict)
    min_distance_m: float | None = None
    any_in_proximity: bool = False
    all_in_proximity: bool = False


def friendly_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    if state and state.name:
        return state.name
    return entity_id.split(".")[-1].replace("_", " ").title()
