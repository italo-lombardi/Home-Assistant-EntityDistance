"""Lovelace cards read sensors by entity_id suffix; those must exist in the integration.

The cards resolve `sensor.<slug>_<suffix>` where <suffix> is the slugified English entity
name (translations/en.json). Renaming an entity there silently blanks a card field, so
cross-check every suffix the card JS reads against en.json.
"""

import json
from pathlib import Path
import re

PKG = Path(__file__).parent.parent / "custom_components" / "entity_distance"
READ_PATTERNS = (
    r'\b_(?:val|num|s)\((?:this\.)?hass, slug, "(\w+)"',
    r"\b(?:binary_)?sensor\.\$\{slug\}_(\w+)",
    r'\b\w+: "(today_\w+_time)"',
)


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _card_suffixes() -> set[str]:
    found: set[str] = set()
    for card in (PKG / "frontend").glob("*-card.js"):
        text = card.read_text()
        for pattern in READ_PATTERNS:
            found.update(re.findall(pattern, text))
    return found


def test_card_suffixes_exist_in_integration():
    entities = json.loads((PKG / "translations" / "en.json").read_text())["entity"]
    known = {
        _slugify(e["name"]) for kind in ("sensor", "binary_sensor") for e in entities[kind].values()
    }
    suffixes = _card_suffixes()
    # Guard against the regexes rotting into a vacuous pass.
    assert {"distance", "settings", "proximity_zone", "approach_speed"} <= suffixes
    assert len(suffixes) >= 15
    assert suffixes <= known, (
        f"cards read entities the integration does not create: {suffixes - known}"
    )
