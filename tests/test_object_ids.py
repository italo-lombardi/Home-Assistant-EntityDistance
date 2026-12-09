"""K50: entity_ids must not depend on the instance language."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from custom_components.entity_distance import object_ids
from custom_components.entity_distance.const import BUCKETS
from custom_components.entity_distance.object_ids import EnglishObjectIdMixin

COMPONENT = Path(object_ids.__file__).parent


class _FakeEntity:
    """Stands in for HA's Entity: reports a German (translated) object id."""

    translation_key: str | None = None
    translation_placeholders: dict | None = None

    @property
    def suggested_object_id(self):
        return "Abstand"


class _Pinned(EnglishObjectIdMixin, _FakeEntity):
    _object_id_domain = "sensor"


def _make(key, placeholders=None, cls=_Pinned):
    e = cls()
    e.translation_key = key
    e.translation_placeholders = placeholders
    return e


class TestMixin:
    def test_translation_key_pins_english_name(self):
        assert _make("distance").suggested_object_id == "Distance"
        assert _make("bucket").suggested_object_id == "Proximity Zone"
        assert _make("closing_speed").suggested_object_id == "Approach Speed"

    def test_placeholder_is_substituted(self):
        assert _make("altitude", {"name": "Italo"}).suggested_object_id == "Altitude (Italo)"

    def test_no_translation_key_falls_back_to_entity_default(self):
        # e.g. GPS/last-update sensors with a hard-coded English _attr_name
        assert _make(None).suggested_object_id == "Abstand"
        assert _make("no_such_key").suggested_object_id == "Abstand"

    def test_domain_selects_the_translation_table(self):
        class _Binary(EnglishObjectIdMixin, _FakeEntity):
            _object_id_domain = "binary_sensor"

        assert _make("proximity", cls=_Binary).suggested_object_id == "In Proximity"
        # "proximity" exists only under binary_sensor
        assert _make("proximity").suggested_object_id == "Abstand"


class TestEveryEntityIsPinned:
    """Every translation_key used in code resolves to an English name."""

    @pytest.mark.parametrize("domain", ["sensor", "binary_sensor", "button"])
    def test_static_keys_exist_in_en_json(self, domain):
        src = (COMPONENT / f"{domain}.py").read_text(encoding="utf-8")
        keys = set(re.findall(r'_attr_translation_key = "(\w+)"', src))
        assert keys, domain
        assert keys <= set(object_ids._EN[domain]), keys - set(object_ids._EN[domain])

    def test_dynamic_bucket_keys_exist_in_en_json(self):
        for bucket in BUCKETS:
            assert f"today_zone_time_{bucket}" in object_ids._EN["sensor"]
            assert f"in_{bucket}" in object_ids._EN["binary_sensor"]

    @pytest.mark.parametrize("domain", ["sensor", "binary_sensor", "button"])
    def test_every_entity_class_uses_the_mixin_with_its_domain(self, domain):
        import importlib
        import inspect

        from homeassistant.helpers.entity import Entity

        mod = importlib.import_module(f"custom_components.entity_distance.{domain}")
        classes = [
            c
            for _, c in inspect.getmembers(mod, inspect.isclass)
            if issubclass(c, Entity) and c.__module__ == mod.__name__
        ]
        assert classes
        for c in classes:
            assert issubclass(c, EnglishObjectIdMixin), c
            assert c._object_id_domain == domain, c
