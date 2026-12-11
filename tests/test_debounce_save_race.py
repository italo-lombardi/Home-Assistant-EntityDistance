"""An update arriving while a recalculation is saving is not dropped (debounce 0).

HA's Debouncer drops a timer that fires while its lock is held (the in-flight
recalculate awaiting the state save). With debounce 0 that timer fires on the next
loop iteration, so the arrival waited for the next state change or 1-min tick.
"""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

from homeassistant.helpers.debounce import Debouncer
import pytest

from tests.test_coordinator import _make_calc_pair_coordinator


def _coord(hass):
    coord = _make_calc_pair_coordinator()
    coord.hass = hass
    coord._unloaded = False
    coord._pending_updates = set()
    coord._pending_fixes = set()
    coord._calc_pair = lambda ps, *_a: ps
    coord.async_set_updated_data = MagicMock()
    return coord


# 5 yields: the cooldown-0 timer fires during the save. 1 yield: it is still due when the
# save returns and would fire while the lock is held (needs the cancel before re-arm).
@pytest.mark.parametrize("yields", [1, 5])
async def test_arrival_during_save_is_recalculated(hass, yields):
    coord = _coord(hass)
    batches: list[set[str]] = []
    real_calc = coord._calc_pair

    def calc(ps, a, b, now, pending, fixes):
        batches.append(set(pending))
        return real_calc(ps)

    coord._calc_pair = calc
    saves = 0

    async def save():
        nonlocal saves
        saves += 1
        if saves == 1:
            # A state change lands mid-save, exactly as _async_state_changed does it.
            coord._pending_updates.add("person.bob")
            hass.async_create_task(coord._debouncer.async_call())
            for _ in range(yields):
                await asyncio.sleep(0)

    coord._async_save_state = save
    coord._debouncer = Debouncer(
        hass,
        logging.getLogger(__name__),
        cooldown=0,
        immediate=False,
        function=coord.async_recalculate,
    )
    coord._pending_updates.add("person.alice")
    await coord._debouncer.async_call()
    await hass.async_block_till_done()
    for _ in range(5):
        await asyncio.sleep(0)
    await hass.async_block_till_done()

    pair_count = len(coord._pair_states)
    # Second batch ran and carried the mid-save arrival.
    assert [b for i, b in enumerate(batches) if i % pair_count == 0] == [
        {"person.alice"},
        {"person.bob"},
    ]
    assert not coord._pending_updates
    coord._debouncer.async_shutdown()


async def test_no_rearm_when_nothing_pending(hass):
    coord = _coord(hass)
    coord._async_save_state = AsyncMock()
    coord._debouncer = MagicMock()
    coord._debouncer.async_call = AsyncMock()
    await coord.async_recalculate()
    coord._debouncer.async_call.assert_not_awaited()
