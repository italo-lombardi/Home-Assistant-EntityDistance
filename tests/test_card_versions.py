"""Card JS version constants: bumped only when the card code changes, never ahead of manifest.json."""

import json
from pathlib import Path
import re

PKG = Path(__file__).parent.parent / "custom_components" / "entity_distance"


def _v(s: str) -> tuple[int, ...]:
    return tuple(int(x) for x in s.split("."))


def test_card_versions_not_ahead_of_manifest():
    manifest = json.loads((PKG / "manifest.json").read_text())["version"]
    cards = sorted((PKG / "frontend").glob("*-card.js"))
    assert len(cards) == 3
    for card in cards:
        m = re.search(r'^const \w*CARD_VERSION = "([^"]+)";', card.read_text(), re.M)
        assert m, f"no CARD_VERSION in {card.name}"
        assert _v(m.group(1)) <= _v(manifest), f"{card.name}: {m.group(1)} > manifest {manifest}"
