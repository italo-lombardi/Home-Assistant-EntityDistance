from __future__ import annotations

import itertools
import logging

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import BUCKETS, DIRECTION_APPROACHING, DOMAIN
from .coordinator import EntityDistanceCoordinator, calc_bucket
from .models import PairState, _zone_match_value, friendly_name, pair_key
from .object_ids import EnglishObjectIdMixin
from .sensor import _pair_device_info

_LOGGER = logging.getLogger(__name__)


def _show(coordinator: EntityDistanceCoordinator, ps: PairState) -> bool:
    """True when a binary sensor should reflect the pair's last-known state.

    Matches the sensor platform's grace behaviour: valid now, or lost signal
    recently enough to still be inside the display grace window (so it holds its
    last on/off instead of flapping to unknown).
    """
    return ps.data_valid or coordinator.is_within_grace(ps, dt_util.now())


class _PairAvailabilityMixin:
    """Same availability as the numeric pair sensors: unavailable once grace expires (K28)."""

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and _show(self.coordinator, self._pair)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: EntityDistanceCoordinator = hass.data[DOMAIN][entry.entry_id]

    def _friendly_name(entity_id: str) -> str:
        return friendly_name(hass, entity_id)

    entities_list = coordinator.entities
    group_name = " & ".join(_friendly_name(e) for e in entities_list)

    _LOGGER.debug(
        "entity_distance: binary_sensor platform setup — entry=%s entities=%s",
        entry.entry_id,
        entities_list,
    )

    sensors: list = []

    group_device_id: str | None = None
    try:
        dev_reg = dr.async_get(hass)
        group_dev_entry = dev_reg.async_get_device_by_identifier(
            (DOMAIN, entry.entry_id), entry.entry_id
        )
        if group_dev_entry is not None:
            group_device_id = group_dev_entry.id
    except Exception:  # noqa: BLE001
        pass

    for a, b in itertools.combinations(entities_list, 2):
        k = pair_key(a, b)
        a_name = _friendly_name(k[0])
        b_name = _friendly_name(k[1])
        pair_dev = _pair_device_info(entry, k, a_name, b_name, group_device_id)
        is_zone_pair = k[0].startswith("zone.") and k[1].startswith("zone.")
        sensors.append(ProximityBinarySensor(coordinator, entry, pair_dev, k, a_name, b_name))
        sensors.append(ReliableBinarySensor(coordinator, entry, pair_dev, k))
        sensors.append(AltitudeAlignedBinarySensor(coordinator, entry, pair_dev, k))
        if not is_zone_pair:
            sensors.append(SameZoneBinarySensor(coordinator, entry, pair_dev, k))
            sensors.append(ApproachingBinarySensor(coordinator, entry, pair_dev, k))
        for bucket in BUCKETS:
            sensors.append(BucketBinarySensor(coordinator, entry, pair_dev, k, bucket))

    # Group-level: any_in_proximity (only useful for 3+ entities)
    if len(entities_list) > 2:
        group_dev = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Entity Distance — {group_name}",
            manufacturer="Entity Distance",
            entry_type=DeviceEntryType.SERVICE,
        )
        sensors.append(AnyInProximityBinarySensor(coordinator, entry, group_dev))
        sensors.append(AllInProximityBinarySensor(coordinator, entry, group_dev))

    async_add_entities(sensors)


class ProximityBinarySensor(
    _PairAvailabilityMixin,
    EnglishObjectIdMixin,
    CoordinatorEntity[EntityDistanceCoordinator],
    BinarySensorEntity,
):
    _object_id_domain = "binary_sensor"
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PRESENCE
    _attr_translation_key = "proximity"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
        entity_a_name: str,
        entity_b_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_proximity"
        self._attr_device_info = device_info

    @property
    def _pair(self) -> PairState:
        return self.coordinator.data.pairs.get(self._pair_key) or PairState(
            entity_a_id=self._pair_key[0], entity_b_id=self._pair_key[1]
        )

    @property
    def is_on(self) -> bool | None:
        ps = self._pair
        if ps.data_valid:
            return ps.proximity
        # Within grace: hold the last valid proximity value instead of the
        # _invalidate-forced False, so a blip doesn't flip in_proximity off.
        if self.coordinator.is_within_grace(ps, dt_util.now()):
            return ps.last_proximity
        return None

    @property
    def extra_state_attributes(self) -> dict:
        return {"hold_active": self.coordinator._resync_holding.get(self._pair_key, False)}


class SameZoneBinarySensor(
    EnglishObjectIdMixin, CoordinatorEntity[EntityDistanceCoordinator], BinarySensorEntity
):
    _object_id_domain = "binary_sensor"
    _attr_has_entity_name = True
    _attr_translation_key = "same_zone"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_same_zone"
        self._attr_device_info = device_info

    @property
    def is_on(self) -> bool:
        # Never returns None — "same zone" is a definite yes/no. Missing
        # state, unknown/unavailable, or not_home all mean "no confirmed
        # named zone match" → False.
        state_a = self.hass.states.get(self._pair_key[0])
        state_b = self.hass.states.get(self._pair_key[1])
        if state_a is None or state_b is None:
            return False
        # A `zone.*` entity's state is a tracker count (e.g. "3"), not the
        # zone name. HA's device_tracker / person sets state to either the
        # literal "home" (for zone.home, see device_tracker/entity.py) or the
        # zone State.name — which is the configured friendly_name (or falls
        # back to object_id). Match that lookup so renamed/non-home zones
        # also resolve correctly.
        zone_a = _zone_match_value(self._pair_key[0], state_a)
        zone_b = _zone_match_value(self._pair_key[1], state_b)
        _no_zone = {"unknown", "unavailable", "not_home"}
        if zone_a in _no_zone or zone_b in _no_zone:
            return False
        return zone_a == zone_b


class BucketBinarySensor(
    _PairAvailabilityMixin,
    EnglishObjectIdMixin,
    CoordinatorEntity[EntityDistanceCoordinator],
    BinarySensorEntity,
):
    _object_id_domain = "binary_sensor"
    """On while the pair's current distance falls in a specific bucket."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
        bucket: str,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        self._bucket = bucket
        self._attr_translation_key = f"in_{bucket}"
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_in_{bucket}"
        self._attr_device_info = device_info

    @property
    def _pair(self) -> PairState:
        return self.coordinator.data.pairs.get(self._pair_key) or PairState(
            entity_a_id=self._pair_key[0], entity_b_id=self._pair_key[1]
        )

    @property
    def is_on(self) -> bool | None:
        ps = self._pair
        if not _show(self.coordinator, ps) or ps.distance_m is None:
            return None
        current = calc_bucket(ps.distance_m, self.coordinator.bucket_thresholds)
        return current == self._bucket


class AnyInProximityBinarySensor(
    EnglishObjectIdMixin, CoordinatorEntity[EntityDistanceCoordinator], BinarySensorEntity
):
    _object_id_domain = "binary_sensor"
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PRESENCE
    _attr_translation_key = "any_in_proximity"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_any_in_proximity"
        self._attr_device_info = device_info

    @property
    def is_on(self) -> bool | None:
        pairs = self.coordinator.data.pairs
        if not any(_show(self.coordinator, ps) for ps in pairs.values()):
            return None
        return self.coordinator.data.any_in_proximity


class AllInProximityBinarySensor(
    EnglishObjectIdMixin, CoordinatorEntity[EntityDistanceCoordinator], BinarySensorEntity
):
    _object_id_domain = "binary_sensor"
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PRESENCE
    _attr_translation_key = "all_in_proximity"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_all_in_proximity"
        self._attr_device_info = device_info

    @property
    def is_on(self) -> bool | None:
        pairs = self.coordinator.data.pairs
        if not any(_show(self.coordinator, ps) for ps in pairs.values()):
            return None
        return self.coordinator.data.all_in_proximity


class ReliableBinarySensor(
    _PairAvailabilityMixin,
    EnglishObjectIdMixin,
    CoordinatorEntity[EntityDistanceCoordinator],
    BinarySensorEntity,
):
    _object_id_domain = "binary_sensor"
    """On while both sides of the pair have ≥ min_updates_reliable fresh GPS fixes
    in the fixed (tumbling) window. Surfaces the same signal that used to ride along as the
    `reliable: bool` field in the (now-removed) bus-event payload, so automations
    can gate on data confidence via a state-change trigger."""

    _attr_has_entity_name = True
    _attr_translation_key = "reliable"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_reliable"
        self._attr_device_info = device_info

    @property
    def _pair(self) -> PairState:
        return self.coordinator.data.pairs.get(self._pair_key) or PairState(
            entity_a_id=self._pair_key[0], entity_b_id=self._pair_key[1]
        )

    @property
    def is_on(self) -> bool | None:
        ps = self._pair
        if not _show(self.coordinator, ps):
            return None
        return self.coordinator.is_reliable(ps)


class AltitudeAlignedBinarySensor(
    _PairAvailabilityMixin,
    EnglishObjectIdMixin,
    CoordinatorEntity[EntityDistanceCoordinator],
    BinarySensorEntity,
):
    _object_id_domain = "binary_sensor"
    """On when both entities are at the same altitude (within threshold)."""

    _attr_has_entity_name = True
    _attr_translation_key = "altitude_aligned"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_altitude_aligned"
        self._attr_device_info = device_info

    @property
    def _pair(self) -> PairState:
        return self.coordinator.data.pairs.get(self._pair_key) or PairState(
            entity_a_id=self._pair_key[0], entity_b_id=self._pair_key[1]
        )

    @property
    def is_on(self) -> bool | None:
        ps = self._pair
        if not _show(self.coordinator, ps):
            return None
        if ps.altitude_delta_m is None:
            return None
        if ps.distance_m is None or ps.distance_m > self.coordinator.proximity_threshold_m:
            return None
        return abs(ps.altitude_delta_m) <= self.coordinator.altitude_aligned_threshold_m

    @property
    def extra_state_attributes(self) -> dict:
        return {"threshold_m": self.coordinator.altitude_aligned_threshold_m}


class ApproachingBinarySensor(
    _PairAvailabilityMixin,
    EnglishObjectIdMixin,
    CoordinatorEntity[EntityDistanceCoordinator],
    BinarySensorEntity,
):
    _object_id_domain = "binary_sensor"
    """On while the pair is actively approaching each other."""

    _attr_has_entity_name = True
    _attr_translation_key = "approaching"

    def __init__(
        self,
        coordinator: EntityDistanceCoordinator,
        entry: ConfigEntry,
        device_info: DeviceInfo,
        pair_key_val: tuple[str, str],
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._pair_key = pair_key_val
        key_str = f"{pair_key_val[0]}__{pair_key_val[1]}"
        self._attr_unique_id = f"{entry.entry_id}_{key_str}_approaching"
        self._attr_device_info = device_info

    @property
    def _pair(self) -> PairState:
        return self.coordinator.data.pairs.get(self._pair_key) or PairState(
            entity_a_id=self._pair_key[0], entity_b_id=self._pair_key[1]
        )

    @property
    def is_on(self) -> bool | None:
        ps = self._pair
        if not _show(self.coordinator, ps) or ps.direction is None:
            return None
        return ps.direction == DIRECTION_APPROACHING
