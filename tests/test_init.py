"""Tests for async_setup_entry and async_unload_entry."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.entity_distance.const import CONF_ENTITIES, DOMAIN


class TestCoordinatorSetupAndUnload:
    def _make_coordinator(self, entities: list[str]) -> MagicMock:
        coord = MagicMock()
        coord.entities = entities
        coord.async_setup = AsyncMock()
        coord._async_recalculate = AsyncMock()
        coord.async_recalculate = AsyncMock()
        coord._async_save_state = AsyncMock()
        coord.async_unload = MagicMock()
        return coord

    @pytest.mark.asyncio
    async def test_setup_entry_stores_coordinator(self):
        from custom_components.entity_distance import async_setup_entry

        hass = MagicMock()
        hass.data = {}
        hass.config_entries = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        entry = MagicMock()
        entry.entry_id = "test_entry"
        entry.data = {CONF_ENTITIES: ["person.alice", "person.bob"]}
        entry.options = {}

        coordinator = self._make_coordinator(["person.alice", "person.bob"])

        with (
            patch(
                "custom_components.entity_distance.EntityDistanceCoordinator",
                return_value=coordinator,
            ),
            patch(
                "custom_components.entity_distance._async_install_card",
                new=AsyncMock(),
            ),
        ):
            await async_setup_entry(hass, entry)

        assert DOMAIN in hass.data
        assert "test_entry" in hass.data[DOMAIN]

    @pytest.mark.asyncio
    async def test_setup_entry_survives_card_install_failure(self):
        # K36: a failing optional card install must not fail the entry.
        from custom_components.entity_distance import async_setup_entry

        hass = MagicMock()
        hass.data = {}
        hass.config_entries = MagicMock()
        hass.config_entries.async_forward_entry_setups = AsyncMock()
        entry = MagicMock()
        entry.entry_id = "test_entry"
        entry.data = {CONF_ENTITIES: ["person.alice", "person.bob"]}
        entry.options = {}
        coordinator = self._make_coordinator(["person.alice", "person.bob"])

        with (
            patch(
                "custom_components.entity_distance.EntityDistanceCoordinator",
                return_value=coordinator,
            ),
            patch(
                "custom_components.entity_distance._async_install_card",
                new=AsyncMock(side_effect=RuntimeError("lovelace storage broken")),
            ),
        ):
            assert await async_setup_entry(hass, entry) is True

        assert hass.data[DOMAIN]["test_entry"] is coordinator
        coordinator.async_unload.assert_not_called()

    @pytest.mark.asyncio
    async def test_unload_entry_removes_coordinator(self):
        from custom_components.entity_distance import async_unload_entry

        hass = MagicMock()
        coordinator = self._make_coordinator(["person.alice", "person.bob"])
        hass.data = {DOMAIN: {"test_entry": coordinator}}

        entry = MagicMock()
        entry.entry_id = "test_entry"

        hass.config_entries = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        result = await async_unload_entry(hass, entry)

        assert result is True
        coordinator.async_unload.assert_called_once()
        assert "test_entry" not in hass.data[DOMAIN]

    @pytest.mark.asyncio
    async def test_unload_entry_flushes_state_before_unload(self):
        # Item 7: a final save must run BEFORE async_unload() (which sets
        # _unloaded, after which saves no-op). Lock the ordering, not just counts.
        from custom_components.entity_distance import async_unload_entry

        hass = MagicMock()
        coordinator = self._make_coordinator(["person.alice", "person.bob"])
        parent = MagicMock()
        parent.attach_mock(coordinator._async_save_state, "save")
        parent.attach_mock(coordinator.async_unload, "unload")
        hass.data = {DOMAIN: {"test_entry": coordinator}}

        entry = MagicMock()
        entry.entry_id = "test_entry"
        hass.config_entries = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        result = await async_unload_entry(hass, entry)

        assert result is True
        coordinator._async_save_state.assert_awaited_once()
        order = [c[0] for c in parent.mock_calls if c[0] in ("save", "unload")]
        assert order == ["save", "unload"]

    @pytest.mark.asyncio
    async def test_unload_entry_save_failure_still_unloads(self):
        # A failing final save must never abort the unload or leak listeners.
        from custom_components.entity_distance import async_unload_entry

        hass = MagicMock()
        coordinator = self._make_coordinator(["person.alice", "person.bob"])
        coordinator._async_save_state = AsyncMock(side_effect=RuntimeError("disk full"))
        hass.data = {DOMAIN: {"test_entry": coordinator}}

        entry = MagicMock()
        entry.entry_id = "test_entry"
        hass.config_entries = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        result = await async_unload_entry(hass, entry)

        assert result is True
        coordinator.async_unload.assert_called_once()
        assert "test_entry" not in hass.data[DOMAIN]

    @pytest.mark.asyncio
    async def test_unload_entry_noop_when_platforms_fail(self):
        from custom_components.entity_distance import async_unload_entry

        hass = MagicMock()
        coordinator = self._make_coordinator(["person.alice", "person.bob"])
        hass.data = {DOMAIN: {"test_entry": coordinator}}

        entry = MagicMock()
        entry.entry_id = "test_entry"

        hass.config_entries = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)

        result = await async_unload_entry(hass, entry)

        assert result is False
        coordinator.async_unload.assert_not_called()
        assert "test_entry" in hass.data[DOMAIN]

    async def test_unload_entry_missing_coordinator(self):
        # Defensive path: entry already gone from hass.data[DOMAIN]. Unload
        # must still succeed (platforms unloaded) without calling coordinator.
        from custom_components.entity_distance import async_unload_entry

        hass = MagicMock()
        hass.data = {DOMAIN: {}}

        entry = MagicMock()
        entry.entry_id = "test_entry"

        hass.config_entries = MagicMock()
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

        result = await async_unload_entry(hass, entry)
        assert result is True


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


class TestModuleHelpers:
    def test_get_version_reads_manifest(self):
        from custom_components.entity_distance import _get_version

        version = _get_version()
        assert isinstance(version, str)
        assert version.count(".") == 2

    @pytest.mark.asyncio
    async def test_async_setup_returns_true(self):
        from custom_components.entity_distance import async_setup

        hass = MagicMock()
        with patch(
            "custom_components.entity_distance._async_purge_orphaned_storage",
            new=AsyncMock(),
        ):
            result = await async_setup(hass, {})
        assert result is True

    @pytest.mark.asyncio
    async def test_async_setup_calls_purge(self):
        from custom_components.entity_distance import async_setup

        hass = MagicMock()
        with patch(
            "custom_components.entity_distance._async_purge_orphaned_storage",
            new=AsyncMock(),
        ) as mock_purge:
            await async_setup(hass, {})
        mock_purge.assert_awaited_once_with(hass)

    @pytest.mark.asyncio
    async def test_async_update_options_reloads_entry(self):
        from custom_components.entity_distance import _async_update_options

        hass = MagicMock()
        hass.config_entries = MagicMock()
        hass.config_entries.async_reload = AsyncMock()
        entry = MagicMock()
        entry.entry_id = "test_entry"

        await _async_update_options(hass, entry)

        hass.config_entries.async_reload.assert_called_once_with("test_entry")


# ---------------------------------------------------------------------------
# _async_purge_stale_resources
# ---------------------------------------------------------------------------


class TestPurgeStaleResources:
    @pytest.mark.asyncio
    async def test_no_lovelace_data(self):
        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        hass.data = {}
        await _async_purge_stale_resources(hass)

    @pytest.mark.asyncio
    async def test_lovelace_attribute_error(self):
        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        lovelace = MagicMock(spec=[])
        hass.data = {"lovelace": lovelace}
        await _async_purge_stale_resources(hass)

    @pytest.mark.asyncio
    async def test_loads_resources_when_not_loaded(self):
        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        resources = MagicMock()
        resources.loaded = False
        resources.async_load = AsyncMock()
        resources.async_items = MagicMock(return_value=[])
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_purge_stale_resources(hass)

        resources.async_load.assert_called_once()

    @pytest.mark.asyncio
    async def test_returns_when_not_storage_collection(self):
        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        resources = MagicMock()
        resources.loaded = True
        resources.async_items = MagicMock(return_value=[{"id": "x", "url": "/foo"}])
        resources.async_delete_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_purge_stale_resources(hass)

        resources.async_delete_item.assert_not_called()

    @pytest.mark.asyncio
    async def test_deletes_stale_resource(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        resources.async_items = MagicMock(
            return_value=[
                {"id": "stale", "url": f"/{DOMAIN}/old-card.js"},
                {"id": "keep", "url": f"/{DOMAIN}/entity-distance-pair-card.js"},
                {"id": "other", "url": "/other-domain/file.js"},
            ]
        )
        resources.async_delete_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_purge_stale_resources(hass)

        resources.async_delete_item.assert_called_once_with("stale")


# ---------------------------------------------------------------------------
# _async_install_card
# ---------------------------------------------------------------------------


class TestInstallCard:
    @pytest.mark.asyncio
    async def test_returns_early_when_already_installed(self):
        from custom_components.entity_distance import _async_install_card

        hass = MagicMock()
        hass.data = {DOMAIN: {"_card_installed": True}}
        hass.async_add_executor_job = AsyncMock()

        await _async_install_card(hass)

        hass.async_add_executor_job.assert_not_called()

    @pytest.mark.asyncio
    async def test_installs_cards_and_sets_flag(self):
        from custom_components.entity_distance import _async_install_card

        hass = MagicMock()
        hass.data = {}
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
        hass.http = MagicMock()
        hass.http.async_register_static_paths = AsyncMock()

        with (
            patch(
                "custom_components.entity_distance._async_purge_stale_resources",
                new=AsyncMock(),
            ),
            patch(
                "custom_components.entity_distance._async_register_lovelace_resource",
                new=AsyncMock(),
            ),
            patch("custom_components.entity_distance._get_version", return_value="0.2.5"),
            patch("custom_components.entity_distance.Path") as mock_path_cls,
        ):
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path.__truediv__ = MagicMock(return_value=mock_path)
            mock_path_cls.return_value.parent = mock_path
            await _async_install_card(hass)

        assert hass.data[DOMAIN]["_card_installed"] is True

    @pytest.mark.asyncio
    async def test_skips_missing_card_file(self):
        from custom_components.entity_distance import _async_install_card

        hass = MagicMock()
        hass.data = {}
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
        hass.http = MagicMock()
        hass.http.async_register_static_paths = AsyncMock()

        register_resource = AsyncMock()

        with (
            patch(
                "custom_components.entity_distance._async_purge_stale_resources",
                new=AsyncMock(),
            ),
            patch(
                "custom_components.entity_distance._async_register_lovelace_resource",
                new=register_resource,
            ),
            patch("custom_components.entity_distance._get_version", return_value="0.2.5"),
            patch("custom_components.entity_distance.Path") as mock_path_cls,
        ):
            mock_path = MagicMock()
            mock_path.exists.return_value = False
            mock_path.__truediv__ = MagicMock(return_value=mock_path)
            mock_path_cls.return_value.parent = mock_path
            await _async_install_card(hass)

        register_resource.assert_not_called()
        hass.http.async_register_static_paths.assert_not_called()

    @pytest.mark.asyncio
    async def test_swallows_static_path_already_registered(self):
        from custom_components.entity_distance import _async_install_card

        hass = MagicMock()
        hass.data = {}
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))
        hass.http = MagicMock()
        hass.http.async_register_static_paths = AsyncMock(side_effect=RuntimeError("dup"))

        register_resource = AsyncMock()

        with (
            patch(
                "custom_components.entity_distance._async_purge_stale_resources",
                new=AsyncMock(),
            ),
            patch(
                "custom_components.entity_distance._async_register_lovelace_resource",
                new=register_resource,
            ),
            patch("custom_components.entity_distance._get_version", return_value="0.2.5"),
            patch("custom_components.entity_distance.Path") as mock_path_cls,
        ):
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path.__truediv__ = MagicMock(return_value=mock_path)
            mock_path_cls.return_value.parent = mock_path
            await _async_install_card(hass)

        assert register_resource.call_count == 3
        assert hass.data[DOMAIN]["_card_installed"] is True


# ---------------------------------------------------------------------------
# _async_register_lovelace_resource
# ---------------------------------------------------------------------------


class TestRegisterLovelaceResource:
    @pytest.mark.asyncio
    async def test_no_lovelace_logs_info(self):
        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        hass.data = {}

        await _async_register_lovelace_resource(hass, "x.js", "/x", "1.0")

    @pytest.mark.asyncio
    async def test_creates_when_no_existing(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        resources.async_items = MagicMock(return_value=[])
        resources.async_create_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(hass, "entity-distance-pair-card.js", "/x", "0.2.4")

        resources.async_create_item.assert_called_once()

    @pytest.mark.asyncio
    async def test_user_managed_resource_with_same_filename_untouched(self):
        """K39: a user's own copy (URL merely containing the filename) is not deleted/rewritten."""
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        resources.async_items = MagicMock(
            return_value=[
                {"id": "1", "url": "/local/entity-distance-pair-card.js"},
                {"id": "2", "url": "/hacsfiles/x/entity-distance-pair-card.js"},
            ]
        )
        resources.async_create_item = AsyncMock()
        resources.async_delete_item = AsyncMock()
        resources.async_update_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass,
            "entity-distance-pair-card.js",
            "/entity_distance/entity-distance-pair-card.js",
            "0.2.4",
        )

        resources.async_delete_item.assert_not_called()
        resources.async_update_item.assert_not_called()
        resources.async_create_item.assert_called_once()

    @pytest.mark.asyncio
    async def test_loads_when_not_loaded(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = False
        resources.async_load = AsyncMock()
        resources.async_items = MagicMock(return_value=[])
        resources.async_create_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(hass, "entity-distance-pair-card.js", "/x", "0.2.4")

        resources.async_load.assert_called_once()

    @pytest.mark.asyncio
    async def test_appends_to_data_when_no_create_item(self):
        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=["loaded", "async_items", "data"])
        resources.loaded = True
        resources.async_items = MagicMock(return_value=[])
        resources.data = [{"type": "module", "url": "/sentinel"}]
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass,
            "entity-distance-pair-card.js",
            "/entity-distance-pair-card.js",
            "0.2.4",
        )

        assert len(resources.data) == 2
        assert resources.data[1]["type"] == "module"

    @pytest.mark.asyncio
    async def test_neither_create_item_nor_data_append_is_noop(self):
        # Defensive: resources object has neither async_create_item nor a
        # mutable data list. Function must return cleanly without raising
        # AND without attempting either insertion path.
        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=["loaded", "async_items"])
        resources.loaded = True
        resources.async_items = MagicMock(return_value=[])
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(hass, "entity-distance-pair-card.js", "/x", "0.2.4")

        # Neither path should have been touched. spec=[...] guarantees these
        # attrs don't exist; assert that nothing pretended to add them.
        assert not hasattr(resources, "async_create_item")
        assert not hasattr(resources, "data")

    @pytest.mark.asyncio
    async def test_dedup_skips_non_storage_collection(self):
        # Duplicates exist but resources is not a ResourceStorageCollection —
        # the delete branch is skipped per iteration, loop still completes
        # without attempting deletion.
        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=["loaded", "async_items", "async_delete_item"])
        resources.loaded = True
        resources.async_delete_item = AsyncMock()
        url_base = "/entity_distance/entity-distance-pair-card.js"
        resources.async_items = MagicMock(
            return_value=[
                {"id": "1", "url": f"{url_base}?automatically-added&0.2.4"},
                {"id": "2", "url": f"{url_base}?automatically-added&0.2.3"},
            ]
        )
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass,
            "entity-distance-pair-card.js",
            f"{url_base}?automatically-added&0.2.4",
            "0.2.4",
        )

        # Non-StorageCollection → delete must be skipped despite duplicates present.
        resources.async_delete_item.assert_not_called()

    @pytest.mark.asyncio
    async def test_removes_duplicates_keeps_first(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        url_base = "/entity_distance/entity-distance-pair-card.js"
        existing = [
            {"id": "1", "url": f"{url_base}?automatically-added&0.2.4"},
            {"id": "2", "url": f"{url_base}?automatically-added&0.2.3"},
            {"id": "3", "url": f"{url_base}?automatically-added&0.2.2"},
        ]
        resources.async_items = MagicMock(return_value=existing)
        resources.async_delete_item = AsyncMock()
        resources.async_update_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass, "entity-distance-pair-card.js", url_base, "0.2.4"
        )

        assert resources.async_delete_item.call_count == 2
        resources.async_update_item.assert_not_called()

    @pytest.mark.asyncio
    async def test_updates_url_when_version_changed(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        url_base = "/entity_distance/entity-distance-pair-card.js"
        existing = [{"id": "1", "url": f"{url_base}?automatically-added&0.2.3"}]
        resources.async_items = MagicMock(return_value=existing)
        resources.async_delete_item = AsyncMock()
        resources.async_update_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass, "entity-distance-pair-card.js", url_base, "0.2.4"
        )

        resources.async_update_item.assert_called_once()

    @pytest.mark.asyncio
    async def test_updates_dict_url_when_not_storage(self):
        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        # Not ResourceStorageCollection — plain object with mutable dict items
        resources = MagicMock(spec=["loaded", "async_items"])
        resources.loaded = True
        url_base = "/entity_distance/entity-distance-pair-card.js"
        item = {"id": "1", "url": f"{url_base}?automatically-added&0.2.3"}
        resources.async_items = MagicMock(return_value=[item])
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass, "entity-distance-pair-card.js", url_base, "0.2.4"
        )

        assert item["url"] == f"{url_base}?automatically-added&0.2.4"

    @pytest.mark.asyncio
    async def test_no_change_when_url_already_current(self):
        from homeassistant.components.lovelace.resources import (
            ResourceStorageCollection,
        )

        from custom_components.entity_distance import _async_register_lovelace_resource

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        url_base = "/entity_distance/entity-distance-pair-card.js"
        existing = [{"id": "1", "url": f"{url_base}?automatically-added&0.2.4"}]
        resources.async_items = MagicMock(return_value=existing)
        resources.async_delete_item = AsyncMock()
        resources.async_update_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_register_lovelace_resource(
            hass, "entity-distance-pair-card.js", url_base, "0.2.4"
        )

        resources.async_update_item.assert_not_called()
        resources.async_delete_item.assert_not_called()


# ---------------------------------------------------------------------------
# async_remove_entry
# ---------------------------------------------------------------------------


class TestRemoveEntry:
    @pytest.mark.asyncio
    async def test_removes_storage_file_on_entry_delete(self):
        from custom_components.entity_distance import async_remove_entry

        hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "abc123"

        store_instance = MagicMock()
        store_instance.async_remove = AsyncMock()

        with patch(
            "homeassistant.helpers.storage.Store",
            return_value=store_instance,
        ) as mock_store_cls:
            await async_remove_entry(hass, entry)

        mock_store_cls.assert_called_once_with(hass, 1, f"{DOMAIN}_group_state_abc123")
        store_instance.async_remove.assert_called_once()


# ---------------------------------------------------------------------------
# _async_purge_orphaned_storage
# ---------------------------------------------------------------------------


class TestPurgeOrphanedStorage:
    @pytest.mark.asyncio
    async def test_deletes_orphaned_file(self, tmp_path):
        from custom_components.entity_distance import _async_purge_orphaned_storage

        storage_dir = tmp_path / ".storage"
        storage_dir.mkdir()
        orphan = storage_dir / f"{DOMAIN}_group_state_deadbeef"
        orphan.write_text("{}")

        hass = MagicMock()
        hass.config.path.return_value = str(storage_dir)
        hass.config_entries.async_entries.return_value = []
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        await _async_purge_orphaned_storage(hass)

        assert not orphan.exists()

    @pytest.mark.asyncio
    async def test_keeps_active_entry_file(self, tmp_path):
        from custom_components.entity_distance import _async_purge_orphaned_storage

        storage_dir = tmp_path / ".storage"
        storage_dir.mkdir()
        active = storage_dir / f"{DOMAIN}_group_state_LIVEENTRY"
        active.write_text("{}")

        entry = MagicMock()
        entry.entry_id = "LIVEENTRY"
        hass = MagicMock()
        hass.config.path.return_value = str(storage_dir)
        hass.config_entries.async_entries.return_value = [entry]
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        await _async_purge_orphaned_storage(hass)

        assert active.exists()

    @pytest.mark.asyncio
    async def test_keeps_corrupt_backup_of_live_entry_deletes_orphan_backup(self, tmp_path):
        # K35: HA Store renames an unreadable file to <key>.corrupt.<ts>; the backup of a
        # live entry must survive, while the backup of a deleted entry is still purged.
        from custom_components.entity_distance import _async_purge_orphaned_storage

        storage_dir = tmp_path / ".storage"
        storage_dir.mkdir()
        live_bak = storage_dir / f"{DOMAIN}_group_state_LIVEENTRY.corrupt.2026-01-01T00:00:00"
        dead_bak = storage_dir / f"{DOMAIN}_group_state_deadbeef.corrupt.2026-01-01T00:00:00"
        live_bak.write_text("{")
        dead_bak.write_text("{")

        entry = MagicMock()
        entry.entry_id = "LIVEENTRY"
        hass = MagicMock()
        hass.config.path.return_value = str(storage_dir)
        hass.config_entries.async_entries.return_value = [entry]
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        await _async_purge_orphaned_storage(hass)

        assert live_bak.exists()
        assert not dead_bak.exists()

    @pytest.mark.asyncio
    async def test_missing_storage_dir_no_error(self, tmp_path):
        from custom_components.entity_distance import _async_purge_orphaned_storage

        missing = tmp_path / ".storage_nonexistent"
        hass = MagicMock()
        hass.config.path.return_value = str(missing)
        hass.config_entries.async_entries.return_value = []
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        await _async_purge_orphaned_storage(hass)  # must not raise

    @pytest.mark.asyncio
    async def test_oserror_on_unlink_logs_warning(self, tmp_path, caplog):
        import logging

        from custom_components.entity_distance import _async_purge_orphaned_storage

        storage_dir = tmp_path / ".storage"
        storage_dir.mkdir()
        orphan = storage_dir / f"{DOMAIN}_group_state_deadbeef"
        orphan.write_text("{}")

        def _raise(missing_ok=False):
            raise OSError("permission denied")

        hass = MagicMock()
        hass.config.path.return_value = str(storage_dir)
        hass.config_entries.async_entries.return_value = []
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        with (
            patch("pathlib.Path.unlink", side_effect=_raise),
            caplog.at_level(logging.WARNING),
        ):
            await _async_purge_orphaned_storage(hass)

        assert "could not remove orphaned storage file" in caplog.text

    @pytest.mark.asyncio
    async def test_ignores_unrelated_files(self, tmp_path):
        from custom_components.entity_distance import _async_purge_orphaned_storage

        storage_dir = tmp_path / ".storage"
        storage_dir.mkdir()
        unrelated = storage_dir / "core.entity_registry"
        unrelated.write_text("{}")

        hass = MagicMock()
        hass.config.path.return_value = str(storage_dir)
        hass.config_entries.async_entries.return_value = []
        hass.async_add_executor_job = AsyncMock(side_effect=lambda fn, *a: fn(*a))

        await _async_purge_orphaned_storage(hass)

        assert unrelated.exists()


class TestCardCacheBuster:
    def test_version_includes_card_content_hash(self):
        import re

        from custom_components.entity_distance import _get_version

        assert re.fullmatch(r"\d+\.\d+\.\d+(-\w+)?&[0-9a-f]{8}", _get_version())

    def test_hash_changes_when_a_card_file_changes(self):
        from custom_components.entity_distance import CARD_FILENAME, _get_version

        card = Path(__file__).parent.parent / "custom_components/entity_distance/frontend"
        card = card / CARD_FILENAME
        original = card.read_bytes()
        before = _get_version()
        try:
            card.write_bytes(original + b"\n// changed\n")
            changed = _get_version()
        finally:
            card.write_bytes(original)
        assert changed != before
        assert changed.split("&")[0] == before.split("&")[0]
        assert _get_version() == before

    @pytest.mark.asyncio
    async def test_old_format_resource_is_updated_to_hashed_url(self):
        from homeassistant.components.lovelace.resources import ResourceStorageCollection

        from custom_components.entity_distance import (
            _async_register_lovelace_resource,
            _get_version,
        )

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        url_base = "/entity_distance/entity-distance-pair-card.js"
        # what 0.5.0-beta.1 registered: same manifest version, no hash
        existing = [{"id": "1", "url": f"{url_base}?automatically-added&0.5.0"}]
        resources.async_items = MagicMock(return_value=existing)
        resources.async_update_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        version = _get_version()
        await _async_register_lovelace_resource(
            hass, "entity-distance-pair-card.js", url_base, version
        )

        resources.async_update_item.assert_called_once_with(
            "1",
            {"res_type": "module", "url": f"{url_base}?automatically-added&{version}"},
        )

    @pytest.mark.asyncio
    async def test_purge_keeps_hashed_card_url_and_still_removes_stale(self):
        from homeassistant.components.lovelace.resources import ResourceStorageCollection

        from custom_components.entity_distance import _async_purge_stale_resources

        hass = MagicMock()
        resources = MagicMock(spec=ResourceStorageCollection)
        resources.loaded = True
        resources.async_items = MagicMock(
            return_value=[
                {
                    "id": "keep",
                    "url": f"/{DOMAIN}/entity-distance-pair-card.js?automatically-added&0.5.0&1a2b3c4d",
                },
                {"id": "stale", "url": f"/{DOMAIN}/old-card.js?automatically-added&0.5.0&1a2b3c4d"},
            ]
        )
        resources.async_delete_item = AsyncMock()
        hass.data = {"lovelace": MagicMock(resources=resources)}

        await _async_purge_stale_resources(hass)

        resources.async_delete_item.assert_called_once_with("stale")
