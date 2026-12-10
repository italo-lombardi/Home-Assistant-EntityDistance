# Changelog

## [0.5.0] - 2026-12-09

> **Behaviour changes to check your automations against:** GPS Speed values change (Companion m/s is now converted to km/h; other sources are auto-detected, `unknown` until learned). Pair binary sensors go `unavailable` (not `unknown`) after the grace window. New pairs get English entity ids regardless of HA language (existing entities are untouched). **Requires Home Assistant 2026.8 or newer** (users on 2026.3-2026.7 must update Home Assistant first; this folds in the never-released 0.4.9).

### Fixed

- **Approach Speed / ETA spikes after one phone was silent** — the interval for the displayed closing speed was measured from the last fix of *either* device, so a phone that reported again after minutes of silence carried its whole displacement over the seconds since the other phone's fix (observed 332 km/h for a real ~26 km/h, and ETA collapsing to under a minute). The interval now starts at that device's own previous report (the same correction the speed filter already had). After a Home Assistant restart, the first fix of a device whose baseline was seeded by the other device no longer yields a speed/ETA (Direction is still shown); they resume from the next fix. A single phone with delayed or bursty fixes can still produce one high reading; lower *Max speed (km/h)* to turn those into `unknown` (see README, Approach Speed).
- **Approach Speed / ETA spikes when a cloud tracker re-sent its old location** — an update repeating exactly the previous coordinates (for example a car tracker re-reporting a stale position while *Last Update* ticks) restarted the speed measurement, so when the real new position finally arrived the whole displacement was divided by the few minutes since the re-send (233 km/h for a real 14 km/h move). Such an update still counts for *Last Update* and *Update Count* but is no longer treated as a position fix. Phones with normal GPS jitter are unaffected.
- **Cards could stay on stale JavaScript after an update that kept the same version** — the Lovelace resource URL carried only the manifest version, and the card files are cached by browsers for a long time, so a pre-release and the final release (same version) shared a cache entry. The auto-registered resource URL now also carries a short hash of the card files and existing resources are updated to it on the next start.
- Documentation: the *Wait before reacting* option only merges bursts of updates and does not suppress flapping spaced further apart than the delay (README and all translations); GPS Speed / Heading are present only while the Companion app has a valid value, and a zone side's GPS Accuracy is `unknown`; Last Update / Update Count / Reliable for `person.*` follow only the person entity's own changes; Approach Speed notes (late or bursty fixes, Max speed, restart baseline). Code comments no longer claim zone entities never change state.
- **Card installation failure no longer fails the config entry** — if registering the Lovelace cards raised (for example a broken Lovelace resources store), setup failed *after* the platforms and coordinator were already running, leaving the entry in setup-error with an orphaned coordinator; a manual reload then added a second one. Card installation is optional UI, so a failure is now logged as a warning and the entry loads normally.
- **Card version strings and README resource URLs were stale** — the three card scripts still reported `0.4.5` and the README's manual Lovelace resource URLs carried `?0.4.6`, so following the README gave a stale cache-busting token on every upgrade. Both now match the manifest version, and a new test fails if a card version ever drifts from `manifest.json`.

- **Speed filter falsely rejected real moves after sparse GPS fixes (K12)** — the filter measured the pair-distance jump against the previous *calculation*, which every fix-less 1-minute timer tick and every update of the *other* device re-stamps. A phone that stayed silent for minutes and then reported a fix far away (10 km after 10 min = 60 km/h) was divided by the seconds since the last tick (~1200 km/h) and rejected as `speed_filter`, closing any open proximity session and blanking direction/speed/ETA for that fix; conversely a real teleport arriving within 5 s of a tick skipped the filter entirely. The baseline is now the last point the pair distance actually moved beyond the GPS noise budget, so ticks and sub-noise jitter never re-stamp it (a still pair whose two devices both keep reporting does keep the baseline fresh, so a later bogus jump is still caught). A rejected position is also re-checked (not silently accepted) on the next tick and accepted only once the elapsed time makes it plausible. Reproduced live on a dev HA before the fix (real 99 km/h move logged as 1900.9 km/h > 1000).
- **GPS Speed showed m/s labelled as km/h (K06)** — Home Assistant gives a tracker's `speed` attribute no unit; Companion apps send **m/s**, but the sensor labelled the raw number km/h, so 10 m/s (36 km/h) showed as 10 km/h and the speed bands in the automation examples were off by 3.6×. **Existing GPS Speed values and any automations using their thresholds change.** Companion (`mobile_app`) trackers are now converted ×3.6. For other sources (GPSLogger, Traccar, …) the unit is learned automatically by comparing the reported speed with the speed implied by the tracker's own positions, and the sensor reads `unknown` until it is confident (knots/mph are not guessed). The learned unit is not saved, so it is learned again after every Home Assistant restart; a tracker that reports less often than every 15 minutes or rarely moves 200 m+ between reports may stay `unknown`. No setting. Values above 1000 km/h are dropped.
- **Cards vanished when a pair lost signal (K51)** — the cards discovered pairs through the distance sensor's `entity_a` / `entity_b` attributes, but Home Assistant drops a sensor's attributes while it is unavailable, so a pair whose GPS was lost past the grace window disappeared from the card editors, the group-card graph and the entity-state badges exactly when it mattered. The per-pair **Settings** sensor (which only goes unavailable when the coordinator fails) now carries `entity_a` / `entity_b`, and all three cards discover pairs from it. The distance sensor itself is unchanged.
- **Group card could stay empty after a restart (K52)** — it only watched pairs it had already discovered, so pairs that were not registered yet at the first render were never picked up for 2-entity groups. It now re-checks discovery while pairs are missing.
- **Cards found no entities on instances whose language builds entity IDs from translated names (K50)** — on de/es/nl/… instances HA derived `entity_id` from the translated entity name (`sensor.<pair>_abstand`), while the cards look for the English suffixes (`_distance`, `_proximity_zone`, …). New entities now pin their object id to the English name regardless of language. Entities already registered keep their entity ID (Home Assistant never renames them): rename those to the English suffixes, or remove and re-add the integration. See the README note under *Lovelace Cards*.
- **Pair card diagnostics could show a person's GPS values under the other person's header (K53)** — columns were matched with a lossy name slug that fails for accents and punctuation (`Jean-Luc`, `Zoë`) and never matched the Update Count sensor, falling back to arbitrary order. Columns are now matched by the owner name in each sensor's friendly name.
- **Card editors showed default-on options as unchecked (K54)** when the key was absent from hand-written YAML (and the group card's *Equal spacing* as off although the card uses it by default).
- **Group card printed `unavailable` / `unknown` as a line's zone label (K57)**, and **group discovery could stall or throw for an entity paired with ~16+ others (K79)** — clique search is now capped at 5 entities, the integration's maximum group size.
- **Avatar card** labelled speed "Approach speed" while diverging (now "Diverging speed" like the pair card) and showed initials instead of the avatar picture unless `entity_a` / `entity_b` were set in the card config, although the pair's entities are known (K59, K60).
- **`strings.json` was missing the *Reset Proximity Duration* button name** that `translations/en.json` (and every locale) already had (K29); the `already_configured` abort text said "entity pair" although groups of 2-5 entities are supported (K34). A new test keeps `strings.json`, `en.json` and every locale in sync.
- **Direction after a long outage (K13)** — once a pair had been invalid longer than the display grace window, the old direction baseline was kept. The first fix after e.g. an overnight phone-off was measured against a baseline hours old, giving a bogus ~0.6 km/h closing speed, an ETA pinned at 1440 min and a direction that could commit on one fix. The baseline and direction streak are now dropped when the grace window expires (a short blip inside grace still keeps them).
- **Last Seen Together `apart_duration_s` stuck at 0.0 (K17)** — for a pair that was in proximity when it went offline, the attribute stayed `0.0` for the whole outage past the grace window. Once grace expires it now reports the real time since the pair was last together (counted from when it went offline, so it jumps from `0.0` to roughly the grace length at that moment), so "reunited after N hours" automations work.
- **Binary sensors `unknown` vs numeric `unavailable` after grace expiry (K28)** — the per-pair binary sensors (In Proximity, Reliable, the five distance-bucket sensors, Same Altitude, Approaching) now go `unavailable` together with the numeric sensors once the grace window has expired, as the 0.4.1 changelog promised. Automations that matched `unknown` on these binary sensors should match `unavailable` (or use `not is_state(..., ['on','off'])`). Same Zone is unchanged (it is always on/off) and so are the group Any/All In Proximity sensors.
- **Orphan cleanup deleted storage recovery backups (K35)** — the startup purge of leftover storage files also removed the `entity_distance_group_state_<entry_id>.corrupt.<timestamp>` copy that Home Assistant keeps after a corrupted store, for live entries. Those backups are now kept (backups of deleted entries are still cleaned up).
- **v0.1.x migration (K31, K32)** — a v1 entry with no usable entity data stayed marked as migrated after reporting the error, so the next restart loaded it silently empty; it now stays unmigrated and fails the same way until fixed. Migrated v1 entries also now get the current-format unique ID, so adding the same combination of entities again is correctly rejected as already configured.
- **Resync hold re-seeded the direction baseline with a zone-centre distance (K15)** — for a pair where one side is home via a presence scanner, the hold kept writing the zone-centroid distance as the direction/speed baseline, so the first GPS fix after the hold could show a false approaching/diverging with a bogus speed and ETA. The baseline is now left empty in that case.
- **Today counters kept yesterday's values while a pair was unavailable (ED-B4)** — if a pair's entity was unavailable/unknown across midnight and the pair was not in proximity, Today Proximity Time and the Today Zone Time sensors kept showing yesterday's totals until the entity recovered. They now reset at midnight regardless.
- **Today Proximity Time over-counted by one tick per entry (ED-B5)** — the tick on which a pair came within the proximity distance credited the whole interval since the previous tick (normally up to 60 s, more after a silence) as proximity time and put it in the closer zone bucket. That interval is now booked in the previous zone bucket and not as proximity time, so Today Proximity Time agrees with Proximity Duration.
- AUTOMATION_EXAMPLES: example 12 used a non-existent ETA entity id, example 8 said "above"/"below" backwards, example 7 used a group id that does not exist for most setups, and example 15's comment misdescribed the time condition. Pair/group id derivation is now explained.
- **Last Update stayed accurate during the resync hold (ED-B14)** — when a tracker was silent for longer than the resync silence, the Last Update sensor jumped to the moment the hold expired, as if an update had arrived, and repeated that every ~11 minutes. The hold now keeps its own hidden re-arm clock, so Last Update only ever shows a real update from the device.
- **Speed filter now also protects pairs with a zone (ED-B13)** — a person-to-`zone.*` pair (for example a person and `zone.home`) skipped the speed/teleport filter entirely, so a single bad GPS fix hundreds of kilometres away was accepted into distance, proximity and today totals. A real zone is a fixed point, so the person's jump is now rejected like in any other pair. A person who is home via a presence scanner (no GPS) is still excluded from the filter.
- Today proximity and per-zone time no longer under-report after a GPS silence/resync hold: the window up to the hold expiry is now credited the same way as the lifetime proximity duration (previously up to one tick per hold was lost; with a 0 s hold the whole last tick).
- Speed unit auto-detection now works for trackers that report more often than every 30 s (e.g. Traccar, OwnTracks, GPSLogger): the position anchor is kept until it is 30 s old instead of being replaced on every fix.
- The speed filter no longer falsely rejects the first fix of a device that was silent for minutes while the other device kept updating; that fix is judged over the device's own silence.
- After a restart, last-known distance/direction/closing speed/ETA/proximity are no longer shown as current if they are older than the grace window (e.g. HA restarted after a day with the phone offline); counters are still restored. The age is measured from when the values were last valid (see the *Restart staleness* entry below), not from when the file was saved. Older stores without a timestamp load as before.
- Upgrading a v0.1.x install no longer orphans the Refresh Location button or creates a duplicate with a `_2` entity_id: the migration leaves its group-level unique_id untouched.
- The card auto-registration no longer deletes or rewrites a user-managed Lovelace resource (HACS, `/local/...`) whose URL merely contains the card filename; only `/entity_distance/<card>.js` resources are managed.
- Settings diagnostic sensor: class docstring now documents the real state format (no behaviour change).
- Lovelace cards (pair, avatar, group): distance, approach speed, elevation difference and GPS accuracy now follow the sensor's display unit, so Home Assistant installs using US customary units (ft, mph) no longer show values such as "3.3 km" for 1000 m or label feet as "m".
- Group card: shows "No signal" in the header when every visible pair has lost signal, instead of "0 of N pairs in proximity".
- Group card: a missing distance entity no longer renders a "NaN m" edge label.
- Group card: hiding entities down to fewer than two visible nodes now clears the old graph in the editor preview.
- Lovelace cards: an entity in a named zone shows the zone name as is (for example "Joe's Gym"), instead of a mangled title-cased version.
- Avatar card: the editor option "None (show initials)" now works (stored as `entity_a: none` / `entity_b: none`); changing the pair in the editor clears stale entity overrides.
- Pair card: no empty stat box and divider when the time-together values are unavailable; "since" under Proximity duration shows the date only, like the avatar card.
- Card picker preview: all three cards now offer a stub config that their `setConfig` accepts even when no pairs exist yet.
- **Options help texts now match the real behaviour (K08, ED-B6)** — "Updates required for reliability" (formerly "Consecutive updates required...") and "Only trigger when data is reliable" described consecutive, consistent updates. The reliability check is a plain count of any state or attribute update of each tracker inside the last 30 minutes. The "Max GPS error radius" help said over-limit fixes are ignored; they are treated like a signal loss (pair marked invalid), and the "Display grace window" help said sensors report `unknown` afterwards; they report `unavailable`. Corrected in the English source and all 28 translations.
- Proximity Tracking Started and Proximity Rate sensor names are now translated in Danish, Spanish, Italian, Norwegian, Dutch, Polish, Portuguese and Swedish (they were shown in English). Entity IDs are unchanged.
- **Restart staleness: a pair that had been invalid for hours showed its old values again after a restart** — the saved timestamp was stamped with the save time on every save, so it only measured how long Home Assistant was down. A pair whose tracker had been unavailable for 3 hours (past the grace window) kept re-saving its old distance/direction/proximity with a fresh timestamp, and after a restart they were shown as current for another full grace window. The store now keeps, per pair, when the values were last valid (the moment signal was lost for an invalid pair) and restores them only if that is within the grace window; the restored grace window counts from that moment, so repeated restarts cannot extend it. Stores written by 0.5.0-beta.1 (save time only) and older stores (no timestamp) still load.
- **Deprecated dict-style `DeviceInfo` mutation (breaks in HA 2027.12)** — pair devices set their parent link with `info["via_device_id"] = ...`. Since HA 2026.11 `DeviceInfo` is a dataclass and item assignment on it logs `Detected that custom integration 'entity_distance' sets DeviceInfo['via_device_id']` and stops working in Home Assistant 2027.12.0. `via_device_id` is now passed as a constructor keyword (only when a group device exists), which works on both the older TypedDict and the dataclass `DeviceInfo`.
- Cards (pair, avatar): duration values (ETA, proximity duration, time together today, no-data time, per-zone times) are now converted from the sensor's unit (s, ms, min, h, d, w) to minutes before formatting; previously a sensor displayed in hours or seconds was shown as minutes.
- Cards (pair, avatar, group): distance and speed conversion now covers every unit HA offers (distance mm, nmi; speed ft/s, in/s, mm/s, in/h, mm/h, in/d, mm/d), instead of treating them as m or km/h.

### Changed

- **Update Count Last N min and Reliable use a sliding window** (was a fixed 30-minute window anchored at the first update that reset to 0 at window end). The count is the number of updates received in the last N minutes; it decays as updates age out (also on the 1-minute refresh) and Reliable only goes off when fewer than *Updates required for reliability* updates remain inside the window. Options help text updated in all languages.
- Documentation: README notes that Android may report ellipsoid-based altitude that differs from the iOS / Home Assistant elevation by tens of metres (geoid separation), so Same Altitude between an Android and an iOS device can be wrong and can flip when vertical accuracy is 0.
- **CI: the card JS test step now fails when its glob matches no test files** — it previously passed silently with zero tests.
- Documentation: README, info.md, AUTOMATION_EXAMPLES.md and SECURITY.md brought in line with the code. Direction (15 m floor, two-fix confirmation, 4x confident move, 5 s minimum interval, teleport cap also when the speed filter is off), Approach Speed (noise-budget subtraction), the 24 h ETA cap, Proximity Duration accumulation, the reliability counter (a plain count, not consecutive), the accuracy and speed filters (treated as signal loss, not ignored), the State sensor (zone rewrite, unavailable outside grace), Diagnostic-section placement of GPS sensors, entity counts (46 per person pair, 49 for a 2-entity group), the Approaching binary sensor, the group Settings sensor, zone-zone pairs, the Max vertical GPS error option, card options (`show_settings`, group `show_state`, `slug`, group `entities` count), the recorder glob example and the supported-versions policy are now described as they actually behave.
- CI now runs the test suite twice: against the newest supported Home Assistant and against the minimum version declared in `hacs.json` (2026.8). Duplicate push+pull-request runs are cancelled/avoided, and the `ruff` pin lives in `requirements_lint.txt` so Dependabot tracks it.
- The release workflow now refuses to publish when the tag does not match `manifest.json`, when CI is not green on the tagged commit, or when `CHANGELOG.md` has no entry for the version.
- Test-suite hardening (no runtime change): a real `EVENT_HOMEASSISTANT_STOP` test against a real debouncer, pinned `unique_id` contract for sensors and binary sensors, a cross-check that the Lovelace cards only read entities the integration creates, stricter commute-direction and corrupt-storage assertions, and the removal of a shadowed pytest config and an unused `cspell.json`.
- `smoke_v052.py` now checks the rotated old-boot log (`SMOKE_LOG_FILES`) and reports SKIP instead of a vacuous PASS; removed duplicate `smoke_v044.py`; corrected `simulate_movement.py` comments.
- **Direction, Approach Speed and ETA work when one side is home via a presence scanner (ED-B12)** — previously a person at home through WiFi/BT (no GPS, position = zone centre) made Direction, Approach Speed and ETA `unknown` for the whole pair, which hid the common "someone is driving home" case. The scanner side is now treated as a fixed point. If a side switches between GPS and scanner, the baseline restarts and Direction stays `unknown` for that update. Pairs where both sides are scanner/zone still report Stationary.
- **Docs: Update Count and Last Update count any state or attribute update (ED-B15)** — the README described them as counting location updates; they count every state or attribute update of the tracker (for example battery level). Reliable measures that the device is actively reporting.
- **Docs: Home Assistant downtime after a restart (ED-B1/K07)** — the README said downtime shows up as Today Unaccounted Time. It is intentionally credited to the current zone bucket (and to proximity time if the pair was in proximity when HA stopped); only invalid ticks, pre-setup hours and time before the saved timestamp stay unaccounted.
- Pair and avatar cards show a neutral "No signal" badge instead of "Not in Proximity" when the in-proximity sensor is `unavailable` or `unknown`, so missing data no longer looks like "apart".
- Removed unused translation and icon entries for the GPS Accuracy, Last Update, Update Count and State sensors (and the unused GPS icon entries). These sensors use fixed English names, so nothing changes in the UI.
- Documentation: GPS Speed and GPS Heading show `0` when the tracker reports zero; they are `unknown` only when the tracker does not report them (speed also while its unit is not yet learned). The Signal loss section now lists exactly which sensors go `unavailable` after the grace window and which keep their value. Automation example 8 now triggers on the elevation difference sensor (above 30 m) instead of the Same Altitude binary sensor, which uses the configured threshold (default 5 m). Added notes that tapping a card node/avatar opens that entity's more-info, that card text is English-only (`Home` / `Away`), and the known limitation that a second config entry with the same pair gets `_2` entity IDs the cards cannot discover.
- **Minimum Home Assistant version raised to 2026.8** — `DeviceInfo` only gained the `via_device_id` key (and `async_get_or_create` the matching parameter) in HA 2026.8. On 2026.3–2026.7 the pair devices' `via_device_id` was rejected by the device registry, contrary to the 0.4.6 note that the API was stable since 2026.3. `hacs.json` and the README badge now require 2026.8.0.
- Documentation: the distance, altitude and speed sensors are converted by Home Assistant to the user's unit system (US customary shows ft/mi and mph), so the m / km/h values in the README tables and the numeric thresholds in `AUTOMATION_EXAMPLES.md` apply to the sensor's *display* unit. Both docs now say so, and the examples show how to compare in metres with a template. Option name "Updates required for reliability" now matches the code and translations everywhere.

## [0.4.8] - 2026-11-13

### Fixed

- **Crash on Home Assistant shutdown/restart — `RuntimeError: Executor shutdown has been called`** — on a full HA stop, config entries are never unloaded, so the coordinator's state-change debouncer was never cancelled. Its pending timer is a plain `loop.call_later` handle (not a cancel-on-shutdown job), so HA's task-drain barriers did not cancel it; a debounced `async_recalculate` could then fire during teardown and reach `Store.async_save` → `run_in_executor` after the event loop's default executor had already been torn down (`runner.py` `shutdown_default_executor`), raising `RuntimeError: Executor shutdown has been called`. Observed on a live instance (HA 2026.11.1 / Python 3.14) firing on every configured group at once during a restart. The coordinator now registers an `EVENT_HOMEASSISTANT_STOP` listener that shuts the debouncer down the moment HA begins stopping, so no late recalculate is ever scheduled; `async_recalculate` and `_async_save_state` also early-return while the integration is unloading or HA is stopping (covering the `final_write` window HA's own `Store` guard misses) as defense-in-depth.
- **State not flushed before entry unload/reload** — `async_unload_entry` cancelled the debouncer without a final save, so an options-change reload could drop up to one tick's worth of accumulated proximity counters (`proximity_duration_s`, today totals). The entry-unload path now flushes the latest state before teardown; the save is wrapped so a failed write can never abort the unload or leak the coordinator's listeners.

## [0.4.7] - 2026-10-30

### Added

- **`apart_duration_s` attribute on Last Seen Together** — the Last Seen Together timestamp is re-stamped to *now* on every proximity tick, so while a pair is together its state always moves and "they reunited after N hours apart" can't be expressed as a state trigger. The sensor now carries an `apart_duration_s` attribute: seconds since the pair was last together while they are apart, `0.0` while together or never-seen, clamped to ≥ 0 against clock skew. A reunion automation can fire on `numeric_state` of this attribute.
- **`closest_pair` / `closest_pair_entities` attributes on Minimum Distance** — the group Minimum Distance sensor is a bare number, so *which* pair owns the minimum (and when that hand-off changes) had no state representation. It now exposes `closest_pair` (e.g. `"Alice & Carol"`) and `closest_pair_entities` (`[entity_a, entity_b]`), so a state trigger on the attribute fires when the closest pair changes. Group sensor only (3+ entities).

## [0.4.6] - 2026-10-22

### Added

- **Click an entity to open its more-info dialog (avatar + group cards)** — in the avatar (pair) card, each person column (avatar + name) is now a keyboard-accessible button that opens Home Assistant's native more-info dialog for that entity (person/device_tracker/zone). In the group card, the graph nodes are now clickable for the same, alongside the existing edge click that opens the pair's distance sensor.
- **Storage cleanup on entry removal** — `async_remove_entry` now deletes `.storage/entity_distance_group_state_<entry_id>` when a config entry is removed, preventing leftover storage files.
- **Startup orphan purge** — `async_setup` scans `.storage` for `entity_distance_group_state_*` files whose entry ID no longer exists and removes them. Cleans up files left behind by entries deleted before 0.4.6.

### Fixed

- **Altitude `0.0` no-vertical-fix sentinel** — iOS and HA device trackers report `altitude: 0.0` when they have no vertical GPS fix (`CLLocation` defaults to 0.0 on a 2D-only fix), usually alongside an absent, non-positive, or garbage `vertical_accuracy`. Because 0.0 is a valid sea-level altitude it sailed through the bounds check and poisoned `altitude_delta_m`, the Elevation Difference sensor, and the Same Altitude binary sensor with a phantom sea-level reading — observed on a productive instance where one tracker was stuck at 0.0 while the other held a stable ~34 m, so Elevation Difference swung wildly. `_extract_altitude` now drops a `0.0` reading unless it carries a trustworthy (strictly positive, in-range) `vertical_accuracy`, while keeping a genuine sea-level `0.0` that does. Returning `None` lets the existing home-elevation fallback supply `hass.config.elevation` for an at-home device, and otherwise leaves the altitude sensors `unknown` rather than wrong.
- **iOS 2D-only fix: non-zero altitude with `vertical_accuracy: 0.0`** — iOS devices on a 2D-only GPS fix sometimes report a non-zero altitude (e.g. 8.5 m) alongside `vertical_accuracy: 0.0`. The existing `alt == 0.0` sentinel missed this case, leaving the phantom altitude in place and causing spurious elevation-difference spikes mid-drive. `_extract_altitude` now also drops the altitude when `vertical_accuracy == 0.0` (zero vertical uncertainty is physically impossible for a real fix). `_extract_vertical_accuracy` tightens its range check from `>= 0.0` to `> 0.0` for consistency.
- **Resync hold not cleared on entity unavailability** — if an entity became unavailable while a resync hold was still ticking, the hold expired unnoticed but `_resync_holding` stayed `True`. On the first recovery tick `_invalidate` set `hold_just_expired = True` and bypassed the N=2 direction hysteresis, committing direction from a single fix right after reconnection. `_invalidate` now clears the hold flag when the hold has already expired, so recovery always goes through the hysteresis gate.
- **Negative proximity duration** — if the system clock stepped backward (NTP slew, DST end) between proximity-entry and exit, `proximity_duration_s` could silently go negative. Accumulation is now floored at `max(0.0, ...)`.
- **Storage restore: negative daily accumulators** — `today_proximity_seconds` and per-zone `today_zone_seconds` were restored without validation. Corrupted storage with negative or non-numeric values caused the daily proximity-time sensor to show negative minutes. Both fields are now clamped to ≥ 0.0 on restore; non-numeric zone entries are skipped.
- **HACS minimum Home Assistant version** — `hacs.json` still declared `2024.3.0` while 0.4.6 hard-requires HA 2026.3 (the backward-compat device-registry shims were removed). HACS gates installs and updates on that key, so a user on HA 2024.3–2026.2 could install 0.4.6 and hit an `AttributeError` at startup. Bumped `hacs.json` to `2026.3.0` to match the README badge and the code's actual requirement (Home Assistant's `manifest.json` has no minimum-version field, so `hacs.json` is the authoritative install gate).
- **Direction / approaching / speed / ETA accurate during a real drive** — on a sustained approach (e.g. a 12 km → 40 m drive home) the `direction` sensor read `approaching` on only a few one-tick flickers (mostly `stationary`/`unknown`), `approach_speed` showed impossible values (611 km/h), and `estimated_arrival_time` was garbage. Several compounding causes fixed:
  - *Corrupted motion baseline* — direction and closing speed were measured against `prev_distance_m` / `prev_calc_time`, which the 60-second timer tick overwrites every minute even when no new GPS fix arrived. A sparse GPS fix was compared against a seconds-old timer tick instead of the true minutes-long gap, so the move looked too small to leave `stationary` and the implied speed was inflated ~20×. Direction and speed now use a dedicated last-real-fix baseline (`last_fix_distance_m` / `last_fix_time`) that only advances on an actual GPS fix (or resync-hold expiry), so the delta spans the real inter-fix interval; fix-less timer ticks hold the last committed direction.
  - *Indoor GPS oscillation (hysteresis)* — with typical GPS accuracy (40 m), a single indoor drift of ±45–48 m exceeds the noise threshold and would flip `approaching` ON/OFF every update. Direction requires two consecutive GPS fixes agreeing before committing, so a single oscillating tick is held as `stationary`. To avoid starving real drives, an unambiguous move (`|Δ| ≥ CONFIDENT_MOVE_FACTOR × stationary threshold`) commits `approaching`/`diverging` on the first fix; the two-fix confirmation is kept only for marginal near-threshold moves (the indoor case).
  - *Zone-name blips wiped the streak* — a one-tick `not_home`/unknown flip (common while driving) ran through `_invalidate`, which nulled the direction baseline and candidate. The streak and baseline are now preserved across a brief invalidation while the pair is still inside its display grace window.
  - *Impossible closing speed / ETA* — `closing_speed` was the raw distance-delta rate; the GPS noise-budget subtraction was applied only to the speed *filter*, never to the displayed value, so a single noisy fix could still show an indefensible speed (and feed it into ETA). Closing speed is now computed from the noise-budget-adjusted delta — GPS jitter is stripped (not clamped, so real fast approaches still display), and ETA inherits the corrected speed.
  - *Sub-second rapid-fix spike* — two genuine GPS fixes arriving only a second or two apart (rapid trackers / `debounce=0`) often carry a GPS position jump that, divided by the tiny interval, still fabricated an impossible speed (observed 510 km/h over a 1.9 s pair). Direction and closing speed are now computed only when the real-fix interval is at least `DIRECTION_MIN_INTERVAL_S` (5 s) — matching the floor the speed/teleport filter already used. A shorter pair holds the last direction and leaves the baseline un-advanced, so the interval accumulates until the next fix spans a physically meaningful window.
- **Smoke test debounce timing** — smoke tests for v0.4.3/0.4.4 used `sleep(3)` which is shorter than the `debounce_s=5` on the test entry; bumped to `sleep(7)` (single-inject) and `sleep(6)` (two-inject sequences).
- **Deprecation: `via_device` tuple** — replaced deprecated `via_device=(DOMAIN, id)` tuple with `via_device_id` string in `DeviceInfo`. The old form is removed in HA 2027.8.
- **Deprecation: `async_get_device(identifiers=…)`** — replaced deprecated device-registry lookup with `async_get_device_by_identifier`. The old form is removed in HA 2027.8.
- **Minimum HA version raised to 2026.3** — removes backward-compat runtime sniff code; both new APIs are stable since 2026.3.

## [0.4.5] - 2026-10-03

### Added

- **Reset proximity duration button** — each group device now has a *Reset Proximity Duration* button (diagnostic/config control). Pressing it zeroes the cumulative proximity-duration total for every pair in the group and restarts the count from now. Works correctly mid-proximity (re-anchors the in-progress segment so the sensor drops to 0 immediately) and persists through a restart. Today/zone-time accumulators are untouched — they reset on their own at midnight.

### Changed

- **Altitude stat box label** — card now shows `⛰ Altitude · Δ8m` / `Δ−8m` instead of `same floor` / `different floor`. GPS vertical accuracy (±10–30 m) makes floor detection unreliable; the raw signed delta is more honest and always available when altitude data exists.
- **Duration display rolls over to days and weeks** — cards previously showed long proximity/ETA durations as overflowing hours (e.g. `2480h 27m`). The card formatter now renders the top two units: `≥24h` as `Nd Nh`, `≥7d` as `Nw Nd` (e.g. `103d 8h` → `14w 5d`). Weeks are exact (7 d); nothing above, since the elapsed-seconds total has no calendar for months/years. Durations under an hour are unchanged.
- **`DeviceInfo` import path** — imported from `homeassistant.helpers.device_registry` instead of the deprecated `homeassistant.helpers.entity` alias.

## [0.4.4] - 2026-09-09

### Added

- **18 new translations** — Simplified Chinese (zh-Hans), Traditional Chinese (zh-Hant), Russian, Japanese, Korean, Ukrainian, Czech, Slovak, Hungarian, Romanian, Bulgarian, Croatian, Finnish, Greek, Turkish, Lithuanian, Latvian, Catalan. Brings locale coverage from 11 to 29 languages.
- **Home zone altitude fallback** — when a tracked entity's state is `home` and no GPS altitude is available (e.g. iCloud, network-based trackers), the HA instance elevation (`hass.config.elevation`, set in Settings → System → General) is substituted. Enables `altitude_delta_m` and `same_altitude` binary sensor to work for home entities without requiring GPS altitude reporting.

### Fixed

- **`same_altitude` misleading when far apart** — `binary_sensor.<pair>_same_altitude` previously turned ON whenever altitude matched regardless of distance. Now returns `None` (unavailable) when `distance_m` is unavailable or exceeds the proximity threshold; the "same floor / different floor" card label disappears automatically.
- **`zone.home` altitude shows `?m`** — `zone.*` entities never carry GPS altitude; the home elevation fallback now also applies to `zone.home` (HA reserves this entity ID). Pairs like "Italo & Home" now show `34m / 42m` instead of `34m / ?m`. Other zones are excluded — `hass.config.elevation` is the home elevation only.

## [0.4.3] - 2026-07-22

### Added

- **Altitude sensors** — Altitude (A), Altitude (B), Elevation Difference per pair; read from `altitude` attribute (WGS-84 metres).
- **Same Altitude binary sensor** — `binary_sensor.<pair>_same_altitude` ON when `|elevation delta| ≤ threshold` (default 5 m, configurable 0–100 m).
- **Altitude row in pair/avatar cards** — opt-in `show_altitude: true`; shows `42m (+8m) / 50m` with same-floor hint.
- **Approaching binary sensor** — `binary_sensor.<pair>_approaching` ON while actively closing; skipped for zone-zone pairs.
- **Altitude confidence filter** — `max_vertical_accuracy_m` (default 0 = off); suppresses altitude sensors when vertical GPS error exceeds threshold.
- **GPS Speed, Heading, Vertical Accuracy diagnostic sensors** — per tracked entity, hidden by default.
- **Person → source fallback** — altitude, speed, heading, vertical accuracy auto-read from active source device tracker for `person.*` entities.

### Changed

- **`last_seen_together` live stamp** — updated on every in-proximity tick so the sensor reflects the most recent moment the pair was together; holds the last proximity timestamp after separation. Pair and Avatar cards continue to show "Together now" while in proximity.
- **Zone entities always reliable** — `zone.*` exempt from update-count gate; `binary_sensor.<pair>_reliable` now correctly turns ON for zone-vs-person pairs.
- **`closing_speed` zeroed when stationary** — forced to `0.0` when `direction = stationary`.
- **`last_bucket` persisted** — stored alongside `distance_m`; used by `_invalidate()` for correct cross-midnight zone-time credit.
- **`today_zone_time` `range_from_m` always present** — outermost bucket no longer omits lower bound attribute.
- **`update_count` window boundary** — elapsed check uses `>=` (was `>`), consistent with coordinator.
- **Sensor precision** — GPS-derived values rounded at `native_value` to cut float-noise churn: Altitude/Elevation `round(v,1)`, GPS Speed `round(v,1)`, GPS Heading `round(v)%360`, GPS Vertical Accuracy `round(v,1)`, GPS Accuracy `round(v,1)`.

### Fixed

- **`same_altitude` stale after grace** — now returns `None` (unknown) once display grace window expires.
- **Zone-pair movement section** — `_hasMovementStats()` guard tightened; no longer renders empty Movement section on zone-zone pairs when `show_altitude` is enabled.
- **Person domain check** — `_resolve_gps_source` uses `state.domain` instead of `entity_id.startswith("person.")`.
- **Migration infinite retry** — `async_migrate_entry` now bumps entry version to 2 before returning `False` when entity data is invalid. Previously HA retried migration on every restart indefinitely.

### Notes

- GPS vertical accuracy is typically ±10–30 m. Two people on the same floor may show 5–20 m delta — use thresholds ≥ 30 m in automations.
- **Upgrade:** `person.*` GPS diagnostic sensors that previously returned `unknown` now return real values; review any automations checking `state == 'unknown'` on those sensors.

## [0.4.2] - 2026-07-15

### Fixed

- **Proximity stuck ON past zone boundary.** Exit threshold previously used the
  next zone boundary (hysteresis gap). With `near=1500m` and `mid=10000m`,
  `in_proximity` stayed ON until 10,000m — at 3,527m the sensor showed "Together
  now" despite the pair being clearly outside the selected zone. Exit now equals
  entry: `in_proximity` turns OFF as soon as distance exceeds the zone boundary
  (strict, no gap).
- **Stationary threshold now per-tick, noise-aware.** The hardcoded 50m threshold
  meant a person walking 40m/update always showed as "Stationary". The threshold is
  now computed each tick from the actual GPS accuracy of both devices:
  `max(15m, noise_budget × 0.15)` where `noise_budget` = sum of all four accuracy
  values (prev + current for each entity). Two phones with 10m accuracy → threshold
  ~6m → 40m movement registers as Approaching. Two phones with 100m accuracy →
  threshold ~60m → GPS jitter absorbed as Stationary. Scales correctly with actual
  fix quality rather than a worst-case setting.
- **Double-tick leaks unaccounted time.** When a GPS `state_changed` and the
  1-min clock tick fired together, the debouncer scheduled two `async_recalculate`
  calls. The second credited nothing to zone buckets but advanced `prev_calc_time`,
  leaking ~1min of `today_unaccounted_time` per GPS event (~56min over a day).
  Fixed with a `< 100ms elapsed` guard (`MIN_CALC_ELAPSED_S`) in `_calc_pair`.

### Added

- **Grace window now configurable.** Display grace window moved from hardcoded
  900s to a user-configurable Advanced Filter (`grace_window_s`, range 60–3600s,
  default 900s).
- **GPS silence and freeze duration now configurable.** `resync_silence_s`
  (default 600s, range 60–3600s) and `resync_hold_s` (default 60s, range 0–300s)
  exposed in Advanced Filters.
- **Advanced Filters reordered and described.** All 8 advanced fields now shown
  in order of importance, each with a plain-English description.

## [0.4.1] - 2026-07-13

### Added

- **Display grace window (15 min).** When a pair briefly loses a valid GPS fix
  (blip, tunnel, idle phone), its sensors now keep showing the last known value
  for up to 15 minutes instead of immediately flipping to `unknown`. Once the
  window elapses, they report `unknown` honestly. This stops the intermittent
  flicker on distance, direction, closing speed, ETA, proximity, and reliability
  sensors — the proximity binary sensor holds its last on/off (not forced off)
  through the window. Staleness stays visible via the Last Update sensor and the
  Reliable binary sensor. Grace is display-only — no proximity time is credited
  during the silent window. Restored values after a restart also enter the grace
  window, so a still-offline source goes honestly unknown after 15 minutes rather
  than showing a stale value indefinitely.
- **Motion state persisted across restart.** The last distance/direction/speed/
  ETA are saved and restored, so after a Home Assistant restart these sensors
  show their last value immediately rather than sitting `unknown` until the next
  GPS fix.
- **ETA reason attribute.** The ETA sensor exposes an `eta_status` attribute
  (`approaching` / `not_approaching` / `stationary`) so a card can show why
  there is no ETA instead of a bare `unknown`.

### Changed

- **Both-home direction is now `stationary`.** When both sides of a pair are in
  a zone (e.g. everyone home), Direction reports `stationary` and Closing Speed
  `0` instead of `unknown` — there is no relative motion to measure, and that is
  now stated plainly.
- **Consistent availability.** Numeric and binary sensors for a pair now share
  the same availability, so a single signal loss no longer splits into
  `unavailable` (numeric) vs `unknown` (binary).
- **Statistics volume reduced.** Removed long-term statistics (`state_class`)
  from eight sensors where statistics carried no charting value: Distance,
  Bucket Level, Direction Level, Closing Speed, ETA, GPS Accuracy, Update
  Count, and Proximity Rate. These are categorical, diagnostic, or high-churn
  recomputed values whose mean/sum charts were meaningless. On instances with
  many pairs this table was the dominant database consumer. **No history is
  lost** — the state history graph (recorder states table) still works for all
  of these sensors; only the long-term statistics/mean-charts are dropped. Time
  statistics on the daily-duration sensors (Proximity Duration, Today Proximity
  Time, Today Zone Time, Today Unaccounted Time, Min Distance) are unchanged.

  > Note: Home Assistant caches `state_class` in its entity registry and does
  > not downgrade it automatically on upgrade. Existing long-term statistics for
  > these sensors stop growing but prior rows remain until purged; new installs
  > get the reduced footprint immediately.

## [0.4.0] - 2026-07-05

> **⚠ BREAKING CHANGE — proximity alert distances will change on upgrade**
>
> Version 0.4.0 replaces the separate "entry threshold" and "exit threshold"
> settings with a single **proximity zone selector**. The 'In Proximity' sensor
> now fires when entities enter the selected zone and clears when they move to
> the next zone out — providing the same hysteresis, but defined by the same
> zone boundaries you use for time statistics.
>
> **What changes automatically on upgrade:**
> - Your old `entry_threshold_m` is mapped to the **nearest zone boundary**.
>   For example: entry = 150 m, zones at 200 / 1000 / 5000 / 20000 m → maps to
>   **Very Near (200 m)**. The 'In Proximity' sensor will fire at 200 m instead
>   of 150 m after upgrade.
> - Your old `exit_threshold_m` is dropped. The new exit distance is
>   automatically the **next zone out** from the selected zone. If proximity
>   zone = Very Near (200 m), the sensor clears at Near (1000 m).
> - **Zone boundaries and all accumulated time statistics are preserved.**
>
> **If your automations depend on the exact 'In Proximity' trigger distance,**
> review your zone settings after upgrade via Settings → Integrations →
> Entity Distance → Configure. Adjust zone boundaries to match your intended
> trigger distance.

### Added

- **Unified distance model.** Zone boundaries now define the full distance
  vocabulary. A single "Proximity alert zone" dropdown replaces the separate
  entry/exit threshold fields. Selecting "Very Near" means: alert ON at Very
  Near boundary, alert OFF at Near boundary. This eliminates the redundancy
  where two overlapping distance concepts (alert thresholds and zone boundaries)
  had no enforced relationship and could be set to contradictory values.
- **Config flow restructured.** Distance Settings screen shows zone boundaries
  first (Very Near → Near → Medium → Far), then the alert zone dropdown. The
  "Wait before reacting" (debounce) setting moved to the Advanced Filters
  screen, where it belongs conceptually alongside GPS accuracy and speed filters.
- **Selector labels translated.** The proximity zone dropdown now shows
  translated zone names ("Very Near", "Near", "Medium", "Far") instead of raw
  keys.
- **v2 → v3 config entry migration.** Existing installs are migrated
  automatically on first load. No manual action required.

### Changed

- **Default zone boundaries updated** to more natural values for city and
  suburban use: Very Near 200 m (was 100 m), Near 1000 m (was 500 m),
  Medium 5000 m (was 2000 m), Far 20000 m (was 10000 m). Only affects new
  installs; existing configs keep their stored values.

### Fixed

- **`binary_sensor.in_proximity` no longer flickers during GPS silence.** The
  resync hold previously reset `ps.proximity = False` for 60 s when GPS went
  silent >10 min, causing `in_proximity` to flicker OFF→ON every quiet cycle
  while the person was physically present. Hold now **freezes** proximity state
  — `in_proximity` stays at its last known value for the hold duration. On hold
  expiry, the open session is credited to `proximity_duration_s` and
  `proximity_since` advances, so lifetime counters remain accurate. A new
  `hold_active` attribute on `binary_sensor.in_proximity` lets critical
  automations (security, alarm arming) detect when the hold is active and
  suppress safety-sensitive actions.

- **Direction/speed/ETA now work for zone-vs-person pairs** (e.g. `person.dercy`
  & `zone.home`). Previously permanently `unknown` because the direction guard
  required both sides to be GPS entities. True zone entities (fixed points) now
  produce valid direction after the first tick. Zone-fallback persons
  (scanner-only, collapsed to zone centre) remain excluded since their coords
  are synthetic.

- **GPS teleport guard for direction on zone-vs-person pairs.** A GPS jump on
  the person side could produce nonsense directions (40,000+ km/h). A new guard
  rejects any direction reading where implied speed exceeds `max_speed_kmh` (or
  1,000 km/h when the speed filter is disabled), nulling `prev_distance_m` so
  the next tick starts from a clean baseline.

- **`last_update_home` (zone entity) now correctly shows `unknown`.** The hold
  expiry clock-reset previously stamped `last_update` for zone entities,
  producing a misleading timestamp implying the zone had sent a location update.
  Zones are static and never emit `state_changed`. Only non-zone sides now get
  their staleness clock reset on hold expiry.

- **Window boundary corrected (`>` → `>=`).** A GPS update arriving at exactly
  `T + updates_window_s` was counted in the old window rather than starting a
  new one. The boundary is now closed: elapsed ≥ window resets the count.

- **`today_proximity_time` gap during resync hold fully eliminated.** Two
  separate gaps were found and fixed:
  1. *Active hold ticks* — the hold's early return bypassed the `_elapsed_s`
     accumulation block. Each GPS-silent cycle lost ~1 min per hold tick.
     Fixed: hold path now credits the elapsed slice (tick time − previous calc
     time) before returning.
  2. *Hold expiry tick* — on same-day expiry the gap from `hold_until` to the
     current tick (`now − hold_until`) was not credited. Fixed: expiry path
     now credits this gap to `today_proximity_seconds` and `today_zone_seconds`.

- **Sensors no longer go `unavailable` during resync hold.** The resync silence
  mechanism previously set `data_valid = False`, making all 35+ sensors flash
  `unavailable` for the hold duration. Hold now correctly suppresses only
  proximity entry/exit transitions; sensors keep their last computed values.
  Cumulative sensors (proximity duration, today times, proximity rate, last seen
  together, update counts, tracking started) now report their values regardless
  of GPS staleness — they hold historical facts that do not expire.

- **HA 2026.7 compatibility — zone coordinate fallback.** HA 2026.7 removed
  `latitude`/`longitude` attributes from `person.*` and `device_tracker.*`
  entities whose location comes from a presence scanner (WiFi/BT). These
  entities now carry only a zone-name state (`"home"`, `"work"`, etc.). The
  integration now falls back to the matching zone entity's centre coordinates
  and radius when no GPS coords are found, keeping all sensors valid while a
  person is home. Zone matching resolves by entity object_id, slugified name,
  and `State.name` so renamed zones work without explicit `friendly_name`.
  Existing GPS-tracked entities are completely unaffected.

- **GPS noise false positives — accuracy-adjusted speed filter.** Two phones
  in the same car could trigger a spurious 1300+ km/h speed filter rejection
  when one phone's GPS bounced after a noisy fix. The filter now subtracts the
  combined GPS noise budget (previous and current accuracy for both entities,
  four terms) from the raw distance delta before computing implied speed. A
  position change indistinguishable from GPS noise no longer causes invalidation.
  The outer guard also switches from absolute distance to change magnitude,
  closing a bypass where a teleport landing inside the accuracy bubble could
  skip speed checking entirely.

- **Default `max_accuracy_m` raised from 150 → 300 m.** Phones in motion
  routinely report 100–250 m GPS accuracy. The old default caused sensors to
  flash `unknown` whenever a device's GPS error exceeded 150 m. 300 m rejects
  genuinely bad fixes while tolerating normal mobile GPS noise. Existing config
  entries are unaffected.

- **Filter log levels demoted WARNING → DEBUG.** The accuracy and speed filters
  working as designed is not an error. Both filters now log at DEBUG. WARNING
  is preserved for entity-not-found, invalid coordinates, and storage corruption.

- **`today_proximity_time` no longer over-counts by ~1 minute on hold expiry.**
  When a GPS update arrived at the same time as the scheduled tick after hold
  expiry, the gap credit (`now − hold_until`) and the regular `_elapsed_s`
  accumulation (`now − prev_calc_time`) covered the same ~60 s window, producing
  a +2 s overcredit in the per-minute display. Fixed: `prev_calc_time_snapshot`
  is nulled after the expiry gap is credited, preventing the `_elapsed_s` block
  from double-counting the same interval.

- **Direction/approach speed/ETA no longer show `unknown` for ~1 minute after
  hold expiry.** The resync hold previously nulled `prev_distance_m` and
  `prev_calc_time` on each hold tick, so the expiry tick had no baseline from
  which to compute direction. Fixed: hold ticks now advance `prev_calc_time` and
  `prev_distance_m` to the current values, giving the expiry tick a valid
  baseline and producing `stationary` (or actual movement) immediately rather
  than `unknown` for the first post-hold minute.

### Internal

- 556 tests, 100% line + branch coverage.

## [0.3.1] - 2026-06-22

### Fixed

- **`binary_sensor.<pair>_same_zone` no longer goes `unknown`.** Previously,
  when either side of the pair transitioned through `not_home`, `unknown`, or
  `unavailable` (e.g. a person crossing a zone boundary briefly registers as
  `not_home` before entering the next zone), `is_on` returned `None` and HA
  rendered the binary_sensor as `unknown`. This broke `from:` lists on state
  triggers ("Returning Home" automations skipped the transition). "Same zone"
  is a definite yes/no — when neither side is in a confirmed named zone, the
  pair is not in the same zone. `is_on` now returns `False` in those cases.
  The sensor's state machine is strictly `on` ↔ `off`.

### Changed

- **Default `debounce_s` lowered from 10 → 0.** New installs now react to
  GPS updates instantly. The 10 s window had been smoothing perfectly good
  updates that didn't need smoothing on modern phones. Existing installs
  keep their configured value. Raise to 5–15 s only if you observe jittery
  on/off switching from a noisy tracker.
- **UI label renamed** from "Location update delay (s)" to
  "Wait before reacting (s)" — the old label suggested the integration
  controlled how often phones reported location; it does not. The new
  label and help text describe what the setting actually does (waits
  before recalculating after an update arrives). All 11 translations
  updated.

## [0.3.0] - 2026-06-21

### Breaking

- **All bus events removed.** In v0.2.x the integration fired four event types
  on the HA event bus: `entity_distance_update` (every ~1 minute per pair),
  `entity_distance_enter`, `entity_distance_leave`, and
  `entity_distance_enter_unreliable` (on threshold crossings). A typical
  install generated hundreds of thousands of bus-only events per pair over a
  recorder retention window — events with no history-panel value that bloated
  the recorder `events` table. v0.3.0 deletes all four events and the
  `emit_bus_events` toggle: the coordinator no longer calls
  `hass.bus.fire(...)` at any site. Automations must drive off sensor /
  binary_sensor state-change triggers instead.
- **Migration for users with existing automations:**
  - `event_type: entity_distance_enter` → state trigger on
    `binary_sensor.<pair>_in_proximity` going `off → on`.
  - `event_type: entity_distance_leave` → state trigger on
    `binary_sensor.<pair>_in_proximity` going `on → off`.
  - `event_type: entity_distance_enter_unreliable` → state trigger on
    `binary_sensor.<pair>_in_proximity` going `off → on` with a condition on
    `binary_sensor.<pair>_reliable` being `off`.
  - `event_type: entity_distance_update` → no direct replacement; switch to a
    state trigger on `sensor.<pair>_distance` (or any per-pair sensor) if you
    need a per-tick signal.

  See README → Events for migration examples.

### Added

- `binary_sensor.<pair>_reliable` — on when both sides of the pair have at
  least `min_updates_reliable` GPS fixes in the rolling window. Replaces the
  `reliable: bool` field that used to ride in the bus-event payload, so
  automations can gate on data confidence via a state trigger.
- Public `EntityDistanceCoordinator.is_reliable(ps)` method (renamed from
  `_is_reliable`) so the new binary sensor and external integrations can
  query the same reliability check the coordinator uses internally.

### Removed

- `entity_distance_update`, `entity_distance_enter`, `entity_distance_leave`,
  `entity_distance_enter_unreliable` events and the `EVENT_*` const symbols.
- `emit_bus_events` config option (no longer needed — bus events are gone, not
  opt-in).
- Recorder-hygiene `exclude.event_types` snippet from README — moot once
  nothing fires.

### Internal

- `_invalidate()` lost `was_prox` local; `_calc_pair` lost the entire
  `event_data` dict and threshold-transition fire block.
- 466 tests passing, 100% coverage. `TestCalcPairNoEvents` (group_tracking)
  + `TestNoBusEvents` (coordinator) lock the contract that
  `hass.bus.fire.call_count == 0` across all transitions; new
  `TestReliableBinarySensor` covers the replacement binary sensor.

## [0.2.7] - 2026-06-18

### Added

- 5 per-pair bucket `binary_sensor.<pair>_in_<bucket>` (exactly-one-on); use as automation triggers or `history_stats` inputs.
- `Settings` diagnostic sensor (group + per-pair). State = summary `entry/exit · debounce · zones`; 14 settings as attrs.
- `entity-distance-pair-card` + `entity-distance-avatar-card`: `show_settings` option (default off), two-line wrap-friendly stat-box.
- `today_unaccounted_time` exposes `tracking_started` attribute (context for large initial values on install day).

### Fixed

- `Same Zone` always Off for person↔zone pairs. `zone.*` state is a count, not the zone name. Now compares `zone.home` → literal `"home"` (HA's `STATE_HOME`) and any other zone → `State.name` (matches `device_tracker.entity` exactly), so renamed/non-home zones also resolve.
- `Today Mid/Far/Very Far Time` sensors stuck at 0m. Accumulator was gated by `proximity`, impossible above 500 m. Bucket time now accrues on every valid tick; `today_proximity_time` stays gated.
- `Today Unaccounted Time` formula. Old: minutes since last `prev_calc_time` (returned `None` on invalidation, the case it should be reporting). New: `(now − midnight) − sum(today_zone_seconds)`. Clamped to 0.
- Persistence-load tests timezone-flaky (`date.today()` vs `dt_util.now().date()`).

### Internal

- Rename `_calc_bucket` → `calc_bucket` (now used cross-module).
- `TodayUnaccountedTimeSensor.available` no longer gates on `data_valid`.
- `strings.json` keys + 10 locale translations for new entities.
- 461 passing, 100% coverage.

## [0.2.6] - 2026-06-17

### Fixed

- **Update count diverged from `Last Update` in resync hold** — `update_count_a/b` was incremented inside `_calc_pair`, gated by the resync-hold early-return. `last_update_a/b`, however, is stamped in `_async_state_changed` on every state event. During a hold (or any tick that bails before the counter block), users saw `Last Update: 14m ago` while `Update Count Last 30 min: 0`. Counter increment moved to `_async_state_changed` so both fields advance together. Hold ticks no longer suppress the diagnostic counter (which was misleading anyway — observations were arriving, the integration just declined to use them for distance). Counter still skips `unavailable`/`unknown` arrivals so flapping devices cannot trip the reliability gate without producing a valid fix. Internally, `_update_frequency` was folded into a single `_advance_window(count, window_start, now) -> (count, window_start)` so the count-reset and window-reset boundaries cannot drift apart in a future change.
- **Pair card and avatar card showed `Xh (Y+1)m` instead of `Xh Ym` for proximity duration** — `_formatMinutes` did `Math.floor(min/60)` then `Math.round(min % 60)`, so a sensor value of 29822.78 min rendered `497h 3m` while the sensor source was 497h 2m. Reformatted via `Math.round(min*60)` into total seconds, then `Math.floor` into h/m so the displayed split is internally consistent. Applied to both `entity-distance-pair-card.js` and `entity-distance-avatar-card.js`.
- **Pair card and avatar card relative time floor-rounded, sensor side rounds** — `_formatTs` used `Math.floor(diffMs / 60000)` and floor-of-hours, so a 1h 55m old timestamp showed "1h ago" while HA's built-in formatter (used elsewhere) rounds to "2h ago". Switched to `Math.round` for minutes/hours/days so the card matches sensor displays side-by-side. Applied to both pair and avatar cards.

## [0.2.5] - 2026-06-15

### Fixed

- **Same-day hold flush double-counted `today_proximity_seconds`** — resync hold firing on the same calendar day re-added the full elapsed session to today counters on top of what tick-by-tick accumulation had already credited. Today counters are now only written in the hold flush when the date actually rolled (matching the daily-reset guard). Cross-midnight hold still correctly credits only the post-midnight slice.
- **`_invalidate()` double-counted `today_proximity_seconds`** — same bug as the hold flush: same-day invalidation (GPS gone unavailable, entity removed) re-added the full proximity session elapsed to today counters. Fixed with the same `inv_date_rolled` guard; cross-midnight invalidation credits only the post-midnight slice.
- **`today_zone_seconds` accumulated on every tick regardless of proximity** — zone bucket seconds were written outside the `(ps.proximity or was_proximity)` guard, so every non-proximity tick inflated zone totals. Moved inside the guard so `sum(today_zone_seconds.values())` always equals `today_proximity_seconds`.
- **`EVENT_LEAVE` payload missing 6 fields at `_invalidate()` and hold flush** — both sites fired `EVENT_LEAVE` with only `{entity_a, entity_b}`. Any automation reading `distance_m`, `reliable`, etc. got a `KeyError`. Both sites now emit the full 8-field payload matching the normal EXIT path, with `reliable=False` and `direction=None`.
- **Sensors returned non-`None` when `available=False`** — `ProximityDurationSensor`, `LastSeenTogetherSensor`, `GpsAccuracySensor`, `LastUpdateSensor`, `TodayUnaccountedTimeSensor`, `ProximityTrackingStartedSensor`, and `MinDistanceSensor` all violated the HA contract that `native_value` must return `None` when `available=False`. All guarded. `MinDistanceSensor` gains its own `available` property. `EntityStateSensor` previously checked only `coordinator.last_update_success`; now checks `self.available` (which also gates on `data_valid`).
- **DST boundary midnight arithmetic** — all 5 midnight-computation sites used naive `datetime.replace()` subtraction. On DST fall-back night the subtraction silently under-counted by 1h; on spring-forward it over-counted. All sites now route through UTC via `.astimezone(UTC)` before differencing.
- **`data-entity` attribute in Group Card not fully encoded** — `p.distEntityId.replace(/"/g, "")` stripped only double-quotes. Replaced with the existing `_encodeAttr()` helper that encodes `&`, `"`, `<`, `>`.
- **HA minimum version badge incorrect** — README badge showed `2024.1+` but `hacs.json` requires `2024.3.0`. Corrected.
- **Manual Lovelace resource URLs outdated** — README snippet referenced `?0.2.4` cache-bust version. Updated to `?0.2.5`.
- **`SECURITY.md` listed only `0.1.x` as supported** — updated to `0.2.x ✅ / 0.1.x ❌`.

- **Config entry migration missing** — `async_migrate_entry` (v1 single-pair → v2 group format) was accidentally removed in a cleanup commit. Any user upgrading from 0.1.x got a permanently disabled entry. Migration is restored, with added guards: fewer-than-2-entity lists return `False`, and unknown future versions also return `False` instead of silently succeeding.
- **Proximity duration lost on restart** — when HA restarted while a pair was in proximity, the elapsed time from `proximity_since` to the shutdown was silently discarded. Duration is now credited on restore, and `proximity_since` is advanced to `now` to prevent double-counting. `prev_calc_time` is also set to `now` on restore so the first tick's midnight-flush block does not attempt to flush a stale pre-restart timestamp.
- **Cross-midnight today-time gap** — the pre-midnight interval was added to `today_proximity_seconds` then immediately overwritten by the daily reset (a no-op). Fixed: pre-midnight proximity time is now credited to `proximity_duration_s` (the lifetime counter that survives resets) using `was_proximity` and `prev_distance_m` for correct bucket/flag, and the post-midnight slice is accumulated separately.
- **Resync-hold could permanently suppress EVENT_ENTER** — the proximity entry/exit block ran before the resync-hold early-return, leaving `ps.proximity = True` persisted when the hold fired. Next tick `was_proximity` was True so ENTER never fired; LEAVE fired with no paired ENTER, breaking all automations. Proximity transitions now execute after the hold check.
- **`prev_distance_m`/`prev_calc_time` written before hold check** — hold ticks wrote a bad baseline so the first post-hold tick triggered a spurious speed-filter rejection. These fields are now written after all early-return paths.
- **`_invalidate()` left `ps.proximity = True` stale** — entity going unavailable while in proximity left proximity state and `proximity_since` set, so the next valid observation would credit the entire unavailability window as proximity time. `_invalidate()` now closes the session (credits elapsed duration) and clears proximity.
- **`_updates_window_s` configured but never read** — all window comparisons used the module-level constant `UPDATES_FREQUENCY_WINDOW_S`, silently ignoring the user-configured window. Fixed at all call sites in the coordinator.
- **`datetime.now().astimezone()` used throughout** — on deployments where the OS timezone differs from the HA timezone (common in Docker), daily resets fired at OS midnight instead of HA midnight. All coordinator datetime calls replaced with `dt_util.now()`.
- **`_async_update_data` returned incomplete GroupData** — HA-internal `async_refresh()` calls produced GroupData with `min_distance_m=None` and `any/all_in_proximity=False` always. Now populates all aggregates correctly.
- **Coordinator resource leak on setup failure** — if `async_setup()` or `async_recalculate()` raised, state-change listeners remained active on a zombie coordinator. The coordinator is now unloaded on setup exception.
- **`source.exists()` blocking call on event loop** — called synchronously in `_async_install_card`; moved to `async_add_executor_job`.
- **Bare `except Exception` on static path registration** — swallowed genuine errors (e.g. `AttributeError`, I/O failures) and set `_CARD_INSTALLED_KEY = True`, meaning the card was never served and the error was never retried. Narrowed to `except RuntimeError`.
- **Today-time accumulated before reliability check** — `today_proximity_seconds` was incremented on ticks the reliability filter then rolled back. Accumulation now happens after the check.
- **`AnyInProximity` / `AllInProximity` returned `False` when all pairs had bad GPS** — sensors now return `None` (unavailable) when every pair has `data_valid = False`.
- **`last_seen_together` stamped at wrong moment** — was set on the EXIT detection tick; now stamped on every in-proximity tick and on EXIT.
- **`today_zone_seconds` dataclass field used `None` sentinel** — `field(default_factory=dict)` replaces the `__post_init__` workaround.
- **`_CARD_INSTALLED_KEY` not cleared on last-entry unload** — flag now cleared when no entries remain, preventing stale resources after full reload.
- **GPS coordinates logged at 6 decimal places in DEBUG** — reduced to 2 d.p. (~1 km resolution) to avoid logging precise household locations in debug output that is commonly attached to bug reports.
- **Zone breakdown sensors always blank in Pair Card** — card used `today_very_near_time` / `today_medium_time` patterns but backend creates `today_zone_time_very_near` / `today_zone_time_mid`. All zone suffixes corrected; `_watchIds` updated to match.
- **XSS via `entity_picture` in Group Card** — `entity_picture` URL was interpolated raw into SVG `innerHTML`. Added `_encodeAttr()` helper and applied it to the `href` attribute.
- **Card self-reported version stuck at 0.2.3** — all three cards now report `0.2.5`, matching the manifest and cache-busting URL.
- **Error message contradicted validation rule** — `exit_below_entry` error said "greater than or equal to" but validation rejects equal values. Fixed to "strictly greater than".
- **HACS minimum HA version too low** — `hacs.json` listed `2024.1.0`; `MINOR_VERSION` requires 2024.3+. Updated to `"homeassistant": "2024.3.0"`.
- **`TOTAL_INCREASING` state class on proximity duration sensor** — `ProximityDurationSensor` was incorrectly set to `TOTAL_INCREASING`, which requires a strictly non-decreasing value. The sensor's `native_value` includes a live term `now - proximity_since` that resets to zero on EXIT, causing HA statistics to mark the series as inconsistent. Corrected to `MEASUREMENT`. Daily-reset sensors (`TodayProximityTimeSensor`, `TodayZoneTimeSensor`) correctly use `MEASUREMENT` and were not changed.
- **Duplicate window constant** — `UPDATES_FREQUENCY_WINDOW_S` now derives from `DEFAULT_UPDATES_WINDOW_S`.
- **Dead constant removed** — `BUCKET_THRESHOLDS_DEFAULT` was never used.

## [0.2.4] - 2026-05-31

### Fixed
- **Card install race**: replaced module-level `_CARD_INSTALLED` global with a `hass.data[DOMAIN]` flag, preventing duplicate Lovelace resource registration when multiple config entries set up concurrently
- **Speed filter false rejects**: increased minimum elapsed-time gate from `>0` to `>=5s` before computing implied speed; eliminates spurious `speed_filter` invalidations caused by GPS jitter on rapid successive state events
- **Coord-extraction log spam**: warning log now includes only the relevant location attributes (`latitude`, `longitude`, `location`, `gps_accuracy`) instead of the full state attribute dict, avoiding megabyte-sized log entries for entities with large attribute payloads (e.g. `media_player`)
- **State restore visibility**: persisted state restore failures now log with `exc_info=True`, so the underlying exception is visible instead of being silently swallowed
- **Lovelace `resources.loaded` mutation**: removed direct mutations of `ResourceStorageCollection.loaded`; Home Assistant manages this internally
- **Coordinator API hygiene**: renamed `_async_recalculate` → `async_recalculate` since it is invoked from `async_setup_entry`; the leading underscore was misleading

## [0.2.3] - 2026-05-23

### Added
- **Same Zone binary sensor** — `binary_sensor.*_same_zone` per pair: `ON` when both entities report the same named zone (e.g. both at `home`, both at `work`), `OFF` when they differ, `unavailable` when either entity is `not_home`, `unknown`, or `unavailable`
- **Zone-zone pair sensor reduction** — pairs where both entities are `zone.*` now create only Distance, Proximity Zone, and Proximity Zone Number sensors (motion-dependent sensors skipped: proximity, today-time, direction, speed, ETA, GPS accuracy, state, update count)

## [0.2.2] - 2026-05-22

### Added
- **Group Card: per-node label settings** — `node_settings` config key allows per-entity control of label visibility and position
  - `show_name`: show or hide the entity name label (default: `true`)
  - `show_state`: show or hide the entity state label (default: `true`, inherits global `show_state`)
  - `label_position`: `above`, `below`, or `auto` (default: `auto` — uses centroid-based detection)
  - All three settings are editable in the card editor under a new "Node Labels" section

### Fixed
- **Group Card**: connection line labels on horizontal edges (top row and bottom row) now always appear on the outward-facing side of the line — top-row labels go above, bottom-row labels go below
- **Group Card**: middle node (5-node layout) name/state label no longer flips between above and below on each hass state update — `_nodeLabelSide` cache now resets only on config change, not on every render
- **Group Card**: idle animation (slow node drift) now skips entirely when `fixed_layout: true` — nodes stay on their grid positions with no movement
- **Group Card**: node positions are now clamped to canvas bounds when an existing node is reused after a canvas resize
- **Group Card**: entity list change (add/remove entity) now correctly resets the settled flag and re-runs the force simulation
- **Group Card**: centroid epsilon guard prevents erratic line label flip when edge midpoint is very close to graph centroid
- **Group Card** (code quality): `_zoneColor` and `_dirArrow` use lookup objects instead of if-chains; `_watchIds` uses `flatMap`; `combinations()` hoisted out of loop; node label above/below duplication extracted to `_nodeLabel()` helper; editor pair settings extracted to `_renderPairSettings()`

## [0.2.1] - 2026-05-22

### Added
- **Group Card** (`entity-distance-group-card`) — force-directed SVG graph showing all group entities as circles with labeled connecting lines
  - Lines colored by proximity zone; thicker with glow effect when a pair is in proximity
  - Per-line labels: distance and/or zone text independently configurable per pair
  - Direction arrow on each line (↑ diverging, ↓ approaching, • stationary); hidden when both distance and zone labels are disabled
  - Grid-based initial node layout by entity count: 2 = vertical pair, 3 = triangle, 4 = 2×2, 5 = 3-row with center middle node
  - Adaptive label placement: entity name + state above circle for top-row nodes, below for bottom-row nodes
  - Background rectangles behind text labels to prevent line overlap
  - `fixed_layout` option: equal spacing regardless of real distance (default on)
  - Per-entity hide toggle in editor (eye icon) — hidden entities and all their connecting lines are removed from the graph
  - Badge: "X of N pairs in proximity" counting only visible pairs
  - `pair_settings` per-pair config keyed by sorted entity ID pair (`"entity_a,entity_b"`)
  - Tap a line to open the HA more-info panel for that pair's distance sensor
  - Editor: group selector dropdown, entity order list with ↑/↓ reorder and hide toggle, title field, equal spacing checkbox, per-pair distance/zone label toggles
  - Auto-discovers available groups from hass.states using clique detection — correctly separates multiple config entries
  - `ResizeObserver` ensures correct width in the HA sections layout
  - Idle animation: slow node drift for 6 s after last state update
  - `touch-action: manipulation` on SVG — no tap delay on mobile/Companion app

### Fixed
- Accuracy filter and speed filter no longer leave `data_valid = True` after rejecting a GPS reading — both now call `_invalidate()` so downstream sensors correctly reflect unavailable data
- Proximity duration sensor no longer returns `None` when `data_valid` is `False` but tracking has started — gates on `proximity_tracking_started` instead
- Config flow now rejects equal entry/exit threshold values (previously only rejected exit < entry, allowing a deadlock where entry could never be exited)
- Resync hold now marks `data_valid = False` while the hold is active — prevents stale data appearing valid during silence window
- Group card group discovery uses clique detection instead of BFS — multiple config entries sharing an entity no longer merge into one combined group
- `UpdateCountSensor` returned stale count after 30-min window expired — now returns `0` when window has elapsed
- Pair Card diagnostics showed full device-prefixed label ("Dercy & Italo GPS Accuracy") — labels now hardcoded, `friendly_name` parsing removed
- Pair Card and Avatar Card pair discovery used v0.1.0 `sensor.entity_distance_` prefix — now discovers pairs via `entity_a` attribute; entity ID lookups use `sensor.${slug}_` pattern
- Entity state badges overlapped the divider line below the hero row — added top padding to `.entity-states`
- Lovelace resource updater skipped non-`ResourceStorageCollection` setups — added fallback direct assignment
- Stale Lovelace resources from renamed cards (`entity-distance-card.js`, `entity-distance-people-card.js`) now auto-purged on startup
- Group card blank in `sections` layout — `ResizeObserver` now triggers layout after real card width is known
- `shouldUpdate` in Pair Card and Avatar Card accessed `old.states[id]` without optional chaining — could throw on first render
- `last_seen_together` now records when proximity **ends** (exit) rather than when it begins (entry) — Pair Card shows "Together now" while `in_proximity` is on
- Proximity duration sensor no longer resets to near-zero after HA restart — `proximity_since` is now persisted and restored
- Pair Card "Proximity duration since" timestamp now includes time-of-day, not just date
- Pair Card speed stat box label now reads "Diverging speed" when entities are moving apart
- `datetime.fromtimestamp` in resync hold replaced with `now + timedelta(seconds=...)` for timezone consistency
- `except Exception` in `button.py` now carries `# noqa: BLE001` suppression comment
- `validate.yml` CI workflow now has `permissions: contents: read` — resolves GitHub code scanning warnings

### Changed
- `TodayZoneTimeSensor` exposes `range_from_m` / `range_to_m` state attributes
- Proximity duration and proximity rate stat boxes now share one row when both are enabled
- Lovelace cards renamed: `entity-distance-card` → `entity-distance-pair-card`, `entity-distance-people-card` → `entity-distance-avatar-card`
- Group card badge shows "X of N pairs in proximity" instead of generic "In Proximity" label
- Card versions bumped to `0.2.0`; console log includes `— github.com/italo-lombardi` suffix

## [0.2.1b8] - 2026-05-22

### Fixed
- Group card group discovery uses clique detection instead of connected-components BFS — multiple config entries sharing an entity no longer merge into one combined group
- Group card `getStubConfig` no longer produces a merged entity list when multiple config entries exist

### Changed
- Group card `fixed_layout` defaults to `true` (equal spacing) for new cards
- Group card SVG gets `touch-action: manipulation` — eliminates 300 ms tap delay on mobile/Companion app
- `validate.yml` CI workflow gets `permissions: contents: read` — resolves GitHub code scanning warnings
- README screenshot paths corrected to `assets/screenshots/`
- `info.md` updated with Lovelace Cards section describing all three cards

## [0.2.1b7] - 2026-05-22

### Fixed
- Accuracy filter and speed filter no longer leave `data_valid = True` after rejecting a GPS reading — both now call `_invalidate()` so downstream sensors correctly reflect unavailable data
- Proximity duration sensor no longer returns `None` when `data_valid` is `False` but tracking has started — gates on `proximity_tracking_started` instead
- Config flow now rejects equal entry/exit threshold values (previously only rejected exit < entry, allowing a deadlock where entry could never be exited)
- Resync hold now marks `data_valid = False` while the hold is active — prevents stale data from appearing valid to sensors during the silence window

## [0.2.0] - 2026-05-21

> **Breaking change:** v0.2.0 is not compatible with v0.1.0 config entries. Delete and recreate all Entity Distance integrations after upgrading.

### Added
- **Group tracking** — select 2–5 entities in a single config entry; all pairwise distances are tracked automatically (2 entities = 1 pair, 3 = 3 pairs, 4 = 6 pairs, 5 = 10 pairs)
- Group-level sensors for groups with 3+ entities: Min Distance (sensor), Any In Proximity (binary sensor), All In Proximity (binary sensor)
- Per-pair sub-devices linked to the group device in the HA device registry via `via_device`
- `CONF_ENTITIES` config key (list) replaces the old `entity_a` / `entity_b` pair
- `MINOR_VERSION = 1` added to satisfy HA 2024.3+ config flow requirements
- New config flow validation errors: `too_few_entities`, `too_many_entities` (> 5 entities), `duplicate_entities`
- Reverse entity-to-pairs index in coordinator for O(1) state change routing
- NaN/Infinity guard after `ha_distance()` call
- Domain priority ordering for entity pairs: `person > device_tracker > zone > sensor` — person always listed first in device and sensor names
- Pre-release detection in release workflow: tags matching `vX.Y.ZbN`, `vX.Y.ZaN`, `vX.Y.ZrcN` are automatically marked as GitHub pre-releases

### Changed
- Config flow Step 1 now uses a multi-select entity picker instead of two single-entity pickers
- Button now sends location refresh to all entities in the group (deduplicated)
- Pair device identifiers use entity IDs (not friendly names) — stable across entity renames
- `_calc_pair` is now a sync method (no awaits)
- `any_in_proximity` and `all_in_proximity` filter by `data_valid` before computing
- Group entity IDs fixed — `min_distance`, `any_in_proximity`, `all_in_proximity` no longer have duplicate device name suffix
- `PairData` legacy wrapper class removed
- `async_migrate_entry`, `CONF_ENTITY_A`, `CONF_ENTITY_B` removed — no migration path from v0.1.0

### Changed (deps)
- Bump `pytest-homeassistant-custom-component` to `>=0.13.331` (HA core 2026.5.2)

## [0.1.0] - 2026-05-14

### Added
- Track distance between any two people, devices, or zones
- Sensors: distance, proximity zone, direction, approach speed, estimated arrival time
- Proximity duration — total time spent together, live and accumulated
- Proximity Rate — percentage of tracked time spent together (since tracking started)
- Today proximity time and breakdown by zone (Very Near, Near, Medium, Far, Very Far)
- Last seen together timestamp
- Proximity Tracking Started — when tracking began for this pair (set once, never resets)
- Entity state sensors — mirrors the current Home Assistant state of each tracked person (Home, Away, zone name)
- Today Unaccounted Time — how many minutes today have no GPS data
- Binary sensor: In Proximity (with hysteresis to prevent flickering)
- Button: Refresh Location — requests an immediate GPS update from both devices
- 4 automation events: enter proximity, leave proximity, update, enter (unreliable)
- Configurable proximity thresholds — customize when each zone starts and ends
- Advanced filters — GPS accuracy limit, speed sanity check, reliability requirement
- Two Lovelace cards — data-focused card and people card with avatars
- Cards auto-register as Lovelace resources on load
- Pair history resets automatically if you reconfigure with different entities
- All sensors refresh every minute even when devices don't move
- State persists across HA restarts
- 11 language translations (English, German, French, Spanish, Italian, Portuguese, Dutch, Polish, Danish, Norwegian, Swedish)

### Fixed
- Proximity duration no longer double-counts time across restarts
- Direction sensor correctly uses a 50 m stationary threshold to ignore GPS jitter
- Location refresh button works on both iOS and Android
- Sensors no longer go Unknown after reconfiguring the integration
- Update count correctly tracks per-entity, not shared between both people
