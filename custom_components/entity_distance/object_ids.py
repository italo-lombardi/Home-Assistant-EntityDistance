"""Pin entity_id object ids to the English entity names.

The Lovelace cards address sibling entities by entity_id suffix
(``sensor.<pair>_distance``, ``sensor.<pair>_proximity_zone`` ...). Home
Assistant builds entity_ids from the *translated* entity name when the instance
language is one of its ``NATIVE_ENTITY_IDS`` languages (de, es, nl ...), which
makes those suffixes differ per language. Overriding ``suggested_object_id``
with the English name keeps new entity_ids language-independent. Entities that
are already registered keep their entity_id (the registry never renames).
"""

from __future__ import annotations

import json
from pathlib import Path

# Read once at import (HA imports platforms in an executor, never in the loop).
_EN = json.loads((Path(__file__).parent / "translations" / "en.json").read_text(encoding="utf-8"))[
    "entity"
]


class EnglishObjectIdMixin:
    """Mixin (first in the MRO) that pins ``suggested_object_id`` to English."""

    _object_id_domain: str

    @property
    def suggested_object_id(self) -> str | None:
        name = _EN[self._object_id_domain].get(self.translation_key or "", {}).get("name")
        if name is None:  # no translation_key, e.g. hard-coded English _attr_name
            return super().suggested_object_id
        return name.format_map(self.translation_placeholders or {})
