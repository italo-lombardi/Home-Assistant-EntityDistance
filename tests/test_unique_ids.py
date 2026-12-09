"""Pin the real unique_id contract of sensors and binary_sensors.

unique_ids key the entity registry: changing any of them orphans users' existing
entities (history, customisations) and creates duplicates. These tests run the real
platform async_setup_entry and compare against hard-coded literals, so a refactor
cannot change an id without failing here.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from homeassistant.helpers import device_registry as dr
import pytest

from custom_components.entity_distance import binary_sensor, sensor
from custom_components.entity_distance.const import DOMAIN

P = "E_person.alice__person.bob_"
PAIR_SENSOR_KEYS = [
    "altitude_a",
    "altitude_b",
    "altitude_delta",
    "bucket",
    "bucket_level",
    "closing_speed",
    "direction",
    "direction_level",
    "distance",
    "entity_state_a",
    "entity_state_b",
    "eta",
    "gps_accuracy_a",
    "gps_accuracy_b",
    "gps_heading_a",
    "gps_heading_b",
    "gps_speed_a",
    "gps_speed_b",
    "gps_vertical_accuracy_a",
    "gps_vertical_accuracy_b",
    "last_seen_together",
    "last_update_a",
    "last_update_b",
    "proximity_duration",
    "proximity_rate",
    "proximity_tracking_started",
    "settings",
    "today_proximity_time",
    "today_unaccounted_time",
    "today_zone_time_far",
    "today_zone_time_mid",
    "today_zone_time_near",
    "today_zone_time_very_far",
    "today_zone_time_very_near",
    "update_count_a",
    "update_count_b",
]
PAIR_BINARY_KEYS = [
    "altitude_aligned",
    "approaching",
    "in_far",
    "in_mid",
    "in_near",
    "in_very_far",
    "in_very_near",
    "proximity",
    "reliable",
    "same_zone",
]


async def _unique_ids(platform, entities):
    coordinator = MagicMock()
    coordinator.entities = entities
    coordinator.is_within_grace.return_value = False
    entry = MagicMock()
    entry.entry_id = "E"
    hass = MagicMock()
    hass.states.get.return_value = None
    hass.data = {DOMAIN: {"E": coordinator}, dr.DATA_REGISTRY: MagicMock()}
    added = []
    await platform.async_setup_entry(hass, entry, lambda ents: added.extend(ents))
    ids = [e._attr_unique_id for e in added]
    assert len(ids) == len(set(ids))
    return set(ids)


@pytest.mark.parametrize(
    ("platform", "pair_keys", "group_ids"),
    [
        (sensor, PAIR_SENSOR_KEYS, {"E_settings"}),
        (binary_sensor, PAIR_BINARY_KEYS, set()),
    ],
)
async def test_two_entity_unique_ids(platform, pair_keys, group_ids):
    assert (
        await _unique_ids(platform, ["person.alice", "person.bob"])
        == {P + k for k in pair_keys} | group_ids
    )


@pytest.mark.parametrize(
    ("platform", "pair_keys", "group_ids"),
    [
        (sensor, PAIR_SENSOR_KEYS, {"E_settings", "E_min_distance"}),
        (binary_sensor, PAIR_BINARY_KEYS, {"E_any_in_proximity", "E_all_in_proximity"}),
    ],
)
async def test_three_entity_unique_ids(platform, pair_keys, group_ids):
    names = ["alice", "bob", "carol"]
    ids = await _unique_ids(platform, [f"person.{n}" for n in names])
    pairs = [("alice", "bob"), ("alice", "carol"), ("bob", "carol")]
    assert ids == {f"E_person.{a}__person.{b}_{k}" for a, b in pairs for k in pair_keys} | group_ids
