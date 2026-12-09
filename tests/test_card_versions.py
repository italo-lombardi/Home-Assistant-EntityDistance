"""Card JS version constants must track manifest.json (they drifted to 0.4.5 once)."""

import json
from pathlib import Path
import re

PKG = Path(__file__).parent.parent / "custom_components" / "entity_distance"


def test_card_versions_match_manifest():
    manifest = json.loads((PKG / "manifest.json").read_text())["version"]
    cards = sorted((PKG / "frontend").glob("*-card.js"))
    assert len(cards) == 3
    for card in cards:
        m = re.search(r'^const \w*CARD_VERSION = "([^"]+)";', card.read_text(), re.M)
        assert m, f"no CARD_VERSION in {card.name}"
        assert m.group(1) == manifest, f"{card.name}: {m.group(1)} != manifest {manifest}"
