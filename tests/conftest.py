"""Shared fixtures for entity_distance tests."""

from __future__ import annotations

import importlib.util
import itertools
import sys
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntry
import pytest

# The minimum-HA CI leg runs on pytest-homeassistant-custom-component (pytest-homeassistant
# has no release before HA 2026.11), so alias its helpers to the pytest_homeassistant name.
if importlib.util.find_spec("pytest_homeassistant") is None:
    import pytest_homeassistant_custom_component as _phcc
    import pytest_homeassistant_custom_component.common as _phcc_common

    sys.modules["pytest_homeassistant"] = _phcc
    sys.modules["pytest_homeassistant.common"] = _phcc_common

from custom_components.entity_distance.models import GroupData, PairState, pair_key


@pytest.fixture
def mock_config_entry():
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "test_entry_id"
    entry.data = {
        "entities": ["person.alice", "person.bob"],
        "debounce_s": 0,
        "max_accuracy_m": 200,
        "max_speed_kmh": 150,
        "resync_silence_s": 600,
        "resync_hold_s": 60,
        "grace_window_s": 900,
        "min_updates_reliable": 3,
        "updates_window_s": 300,
        "require_reliable": False,
    }
    entry.options = {}
    return entry


@pytest.fixture
def mock_group_config_entry():
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "test_group_entry_id"
    entry.data = {
        "entities": ["person.alice", "person.bob", "person.carol"],
        "debounce_s": 0,
        "max_accuracy_m": 200,
        "max_speed_kmh": 150,
        "resync_silence_s": 600,
        "resync_hold_s": 60,
        "grace_window_s": 900,
        "min_updates_reliable": 3,
        "updates_window_s": 300,
        "require_reliable": False,
    }
    entry.options = {}
    return entry


@pytest.fixture
def mock_pair_state():
    return PairState(entity_a_id="person.alice", entity_b_id="person.bob")


@pytest.fixture
def mock_group_data(mock_group_config_entry):
    entities = mock_group_config_entry.data["entities"]
    pairs = {}
    for a, b in itertools.combinations(entities, 2):
        k = pair_key(a, b)
        pairs[k] = PairState(entity_a_id=k[0], entity_b_id=k[1])
    return GroupData(pairs=pairs)


def make_state(
    entity_id: str,
    lat: float,
    lon: float,
    accuracy: float | None = None,
    domain: str = "person",
    altitude: float | None = None,
    speed: float | None = None,
    course: float | None = None,
    vertical_accuracy: float | None = None,
):
    from homeassistant.core import State

    attrs = {"latitude": lat, "longitude": lon}
    if accuracy is not None:
        attrs["gps_accuracy"] = accuracy
    if altitude is not None:
        attrs["altitude"] = altitude
    if speed is not None:
        attrs["speed"] = speed
    if course is not None:
        attrs["course"] = course
    if vertical_accuracy is not None:
        attrs["vertical_accuracy"] = vertical_accuracy
    return State(entity_id, "home", attrs)


def make_zone_state(entity_id: str, lat: float, lon: float, radius: float = 100):
    from homeassistant.core import State

    attrs = {"latitude": lat, "longitude": lon, "radius": radius}
    return State(entity_id, "zoning", attrs)
