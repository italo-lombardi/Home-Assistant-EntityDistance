# Behaviour reference (0.5.2)

How 0.5.2 decides Direction, Approach Speed, ETA and the GPS silence freeze.
Code names are in `coordinator.py` / `const.py` unless another file is named (line numbers change too often to pin).

## Direction

Each GPS device keeps its own recent fixes. Each side gets a rate from those fixes; the pair rate is the sum.

| # | Rule | Code |
|---|---|---|
| D1 | Fix list: each GPS device keeps its fixes from the last 120 s plus the one just before, stamped at arrival time (not recalculation time, so debounce does not shift it). A same-position re-send is a normal fix. A fix after the device sent no accepted fix for `resync_silence_s` starts the list again; that single fix counts as rate 0 (no average across a flight or airplane mode). | `_record_fix`, `SLOPE_WINDOW_S` |
| D2 | A fix worse than Max accuracy is left out, and the pair is invalid for that update. | `_calc_pair` |
| D3 | Teleport check, one per device: a fix is ignored if its jump from the same device's last accepted fix, minus both accuracies, over that device's own silence, is faster than Max speed. Ignored = that device stays at its last accepted fix; the pair stays valid and goes on with the other side's updates, silence, midnight and counters. The fix after a rejected one decides which of the two was wrong: when it needs less speed from the rejected fix than from the last accepted one, and the rejected fix is within Max speed of the fix before that, the last accepted fix was the bad one (e.g. a stale low-accuracy fix) and the rejected fix replaces it (only when this fix is itself within Max speed of it). A rejected fix also leaves that device's altitude, vertical accuracy, GPS speed and heading as they were. Max speed 0 = off. | `_record_fix`, `_calc_pair` |
| D4 | Side rate = least-squares slope of that side's distance to the other side's current position. The fixes of the last 120 s are used alone when their rate is at least 2 × their own noise line; otherwise the fix before them is included. A zone, or a scanner zone-centre side, has rate 0. Pair rate = sum of side rates. | `_side_rate`, `WINDOW_RATE_TRUST_FACTOR` |
| D5 | Noise line per side = max(15 m, 2 × mean accuracy) / span of its fixes. A side counts only when its own rate clears its own noise line (a parked partner's jitter adds nothing); counting sides combined by root-sum-square, floor 1 km/h. | `STATIONARY_THRESHOLD_FACTOR`, `STATIONARY_THRESHOLD_MIN_M`, `ETA_MIN_SPEED_KMH` |
| D6 | \|pair rate\| below the line: Stationary. Otherwise Approaching (shrinking) or Diverging (growing). One fix commits; no confirmation step, no holds. | `_calc_pair` |
| D7 | A GPS side with no fix for `resync_silence_s` + `resync_hold_s` (GPS silence + freeze; silence 0 = off) counts as stopped (rate 0). Checked on every recalculation and on the 1-minute tick, so zone pairs clear too. Until then its last rate is kept: a moving phone is never hidden. | `_is_silent`, `_side_rate`, `async_recalculate` |
| D8 | Both sides are zones: Stationary, speed 0. | `_calc_pair` |
| D9 | A scanner zone-centre position empties that device's list. Never compared across a GPS / zone-centre switch. On the switch to the zone centre that side becomes a fixed point (rate 0), so the pair goes on with the partner's rate (Stationary when the partner's rate is inside its noise line; speed and ETA unknown, direction kept, when the partner has no rate yet). On the switch back to GPS direction is kept; after it, speed and ETA are unknown until the device's second GPS fix (S3). The first tick after a restart only records the state. | `_record_fix` |
| D10 | The 1-minute timer tick alone never adds a fix. | `_async_tick` |
| D11 | Invalid pair: the last value shows for the grace window (900 s), then the sensor is unavailable. | `_invalidate` |
| D12 | After a restart, the last direction comes back if it is younger than the grace window; speed and ETA do not (unknown until a rate exists). Each device's list starts from its last accepted fix before the restart, at its real time (stores from before 0.5.2: HA's restored position at the device's last update; none when unknown), so its first real fix after the restart gives a rate over the real time (or counts as stopped after GPS silence). A position Max speed had rejected is saved with its own time and stays rejected across the restart if Max speed, as set now, still rejects it; otherwise it is the device's latest fix. A tracker that loads after the integration keeps its saved fix; its late write of the restored position is the re-write. HA's boot re-write of the restored position moves Last Update (an HA write) but is not a fix and leaves the shown motion alone. | `_async_save_state`, `_async_load_state`, `async_setup`, `_is_boot_rewrite` |

## Approach Speed and ETA

| # | Rule | Code |
|---|---|---|
| S1 | Speed = \|pair rate\| in km/h, nothing subtracted. Also shown while Diverging (speed of separation). | `_calc_pair` |
| S2 | Stationary means speed 0. | `_calc_pair` |
| S3 | The device that just reported has no rate yet (its first fix since a restart with no saved fix, or after a zone-centre position): speed and ETA unknown, direction kept. All pair types. A zone's update leaves the shown values alone; a GPS partner's update counts the side with no rate yet as 0 (one fix: not known to move). | `_calc_pair` |
| S4 | Between fixes the last speed and ETA stay. | `_calc_pair` |
| E1 | ETA = distance / speed. Shown only when Approaching and speed is at least 1 km/h. Capped at 1440 min. | `_calc_pair` |
| E2 | Otherwise the ETA is unknown. Attribute `eta_status`: approaching / stationary / not_approaching. | sensor.py |
| G1 | GPS Speed sensor: reads the tracker's `speed` attribute. Companion app = m/s. Other trackers learn the unit from 8 samples. | `_extract_speed`, models.py |

## GPS silence freeze and zone time

| # | Rule | Code |
|---|---|---|
| H1 | Every trackable device in the pair sends no update (any update counts) for `resync_silence_s` (600 s): proximity is frozen for `resync_hold_s` (60 s). 0 behaves as the help text says. Silence spanning a restart counts: until a device's first update after the restart, its last update before it is used. | `_calc_pair` |
| H2 | During the freeze, distance updates, today's zone time keeps counting every tick, and proximity time too when in proximity. Across midnight the new day starts at midnight (no double counting). | `_calc_pair` |
| H3 | After silence + freeze (with freeze 0, at once): Direction Stationary, speed 0, ETA unknown. The next GPS fix updates them again. A fix that arrives during the freeze counts from its own time: when the freeze ends before it is silence + freeze old, its direction is kept. | `_calc_pair` |
| H4 | Proximity starts at distance ≤ zone limit and ends above it. No margin. | `_calc_pair` |
| H5 | Each valid tick adds the elapsed time to today's zone bucket. Today counters reset at midnight. | `_calc_pair` |
| H6 | Restart: today counters come back only on the same day. An open proximity session gets the downtime credited. | `_async_load_state` |
| H7 | Reliable = each side has 3 or more updates in the last 30 min. A zone always passes. | `_passes` |
| H8 | The pair goes invalid on: missing entity, unavailable, no coordinates, accuracy above 300 m. (A Max speed jump does not invalidate; it is ignored.) An update with no coordinates (a GPS dropout) is not a fix: the device's list and any Max speed rejection stand. The first fix after it gives a rate over the gap, as after any silence shorter than GPS silence. | `_invalidate` |

## Every user-set number is exact

Max speed, Max accuracy, GPS silence and freeze duration are used as set: no hidden caps, floors or fallbacks (Max speed 0 is really off).
