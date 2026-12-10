"""strings.json is the source of truth; translations must mirror its key set."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

COMPONENT = Path(__file__).parent.parent / "custom_components" / "entity_distance"
LOCALES = sorted((COMPONENT / "translations").glob("*.json"))


def _keys(d: dict, prefix: str = "") -> set[str]:
    out: set[str] = set()
    for k, v in d.items():
        out |= _keys(v, f"{prefix}{k}.") if isinstance(v, dict) else {f"{prefix}{k}"}
    return out


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_en_json_mirrors_strings_json():
    strings = _load(COMPONENT / "strings.json")
    en = _load(COMPONENT / "translations" / "en.json")
    assert _keys(strings) == _keys(en)
    assert strings == en


@pytest.mark.parametrize("path", LOCALES, ids=lambda p: p.stem)
def test_locale_has_exactly_the_source_keys(path):
    source = _keys(_load(COMPONENT / "strings.json"))
    assert _keys(_load(path)) == source


def test_reliability_and_filter_help_text_matches_behaviour():
    """Options help must describe the sliding-window update count and signal-loss handling."""
    for step in ("config", "options"):
        adv = _load(COMPONENT / "strings.json")[step]["step"]["advanced"]
        data, desc = adv["data"], adv["data_description"]
        assert "onsecutive" not in data["min_updates_reliable"]
        assert "onsecutive" not in desc["min_updates_reliable"]
        assert "onsecutive" not in desc["require_reliable"]
        assert "last 30 minutes" in desc["min_updates_reliable"]
        assert "fixed" not in desc["min_updates_reliable"]
        assert "fixed" not in desc["require_reliable"]
        assert "signal loss" in desc["max_accuracy_m"]
        assert "unavailable" in desc["grace_window_s"]
        assert "unknown" not in desc["grace_window_s"]


def _code_translation_keys() -> list[re.Pattern[str]]:
    """Regexes for every translation_key the python platforms assign (f-strings included)."""
    src = "".join(p.read_text(encoding="utf-8") for p in COMPONENT.glob("*.py"))
    keys = re.findall(r'translation_key = f?"([^"]+)"', src)
    return [re.compile("^" + re.sub(r"\{\w+\}", r"\\w+", k) + "$") for k in keys]


@pytest.mark.parametrize("filename", ["strings.json", "icons.json"])
def test_no_dead_entity_keys(filename):
    """Entity keys without a matching translation_key in code are never used by HA."""
    patterns = _code_translation_keys()
    dead = [
        f"{platform}.{key}"
        for platform, keys in _load(COMPONENT / filename)["entity"].items()
        for key in keys
        if not any(p.match(key) for p in patterns)
    ]
    assert not dead


@pytest.mark.parametrize("lang", ["da", "es", "it", "nb", "nl", "pl", "pt", "sv"])
@pytest.mark.parametrize("key", ["proximity_tracking_started", "proximity_rate"])
def test_sensor_name_is_translated(lang, key):
    en = _load(COMPONENT / "translations" / "en.json")["entity"]["sensor"][key]["name"]
    name = _load(COMPONENT / "translations" / f"{lang}.json")["entity"]["sensor"][key]["name"]
    assert name != en
