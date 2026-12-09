"""strings.json is the source of truth; translations must mirror its key set."""

from __future__ import annotations

import json
from pathlib import Path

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
