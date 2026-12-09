"""K50 end-to-end: real HA registry on a German instance still yields English ids."""

from __future__ import annotations

import inspect
from unittest.mock import patch

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.entity_distance.const import DOMAIN


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    return


@pytest.fixture(autouse=True)
def _via_device_id_compat():
    """The integration needs HA 2026.8 (via_device_id); older test envs lack it."""
    orig = dr.DeviceRegistry.async_get_or_create
    if "via_device_id" in inspect.signature(orig).parameters:
        yield
        return

    def _drop_via(self, **kwargs):
        kwargs.pop("via_device_id", None)
        return orig(self, **kwargs)

    with patch.object(dr.DeviceRegistry, "async_get_or_create", _drop_via):
        yield


async def test_german_instance_gets_english_entity_ids(hass):
    hass.config.language = "de"
    for pid, lat in (("alice", 52.0), ("bob", 52.01)):
        hass.states.async_set(
            f"person.{pid}",
            "not_home",
            {"latitude": lat, "longitude": 13.0, "gps_accuracy": 10, "friendly_name": pid.title()},
        )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={"entities": ["person.alice", "person.bob"]},
        unique_id="alice-bob",
    )
    entry.add_to_hass(hass)
    # The card installer needs hass.http, which the test hass doesn't have.
    with patch("custom_components.entity_distance._async_install_card"):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    ids = {
        e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    for expected in (
        "sensor.alice_bob_distance",
        "sensor.alice_bob_proximity_zone",
        "sensor.alice_bob_approach_speed",
        "sensor.alice_bob_estimated_arrival_time",
        "sensor.alice_bob_elevation_difference",
        "sensor.alice_bob_settings",
        "binary_sensor.alice_bob_in_proximity",
    ):
        assert expected in ids, (expected, sorted(ids))

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
