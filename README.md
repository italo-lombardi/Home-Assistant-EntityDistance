# Entity Distance for Home Assistant

<a href="https://github.com/italo-lombardi/Home-Assistant-EntityDistance/releases"><img src="https://img.shields.io/github/v/release/italo-lombardi/Home-Assistant-EntityDistance" alt="GitHub Release"></a>
<a href="https://www.home-assistant.io/integrations/#marketplace"><img src="https://img.shields.io/badge/Marketplace-Integration-41BDF5.svg" alt="Home Assistant Marketplace"></a>
<a href="https://github.com/italo-lombardi/Home-Assistant-EntityDistance"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.entity_distance.total&label=installs&color=41BDF5" alt="HACS Installs"></a>
<a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-2026.8%2B-blue.svg" alt="Home Assistant"></a>
<a href="https://github.com/italo-lombardi/Home-Assistant-EntityDistance/blob/main/LICENSE"><img src="https://img.shields.io/github/license/italo-lombardi/Home-Assistant-EntityDistance?logo=gnu&logoColor=white" alt="License"></a>
<img src="https://img.shields.io/badge/coverage-100%25-brightgreen" alt="Test Coverage">
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-ffdd00?style=flat&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/italolombardi)
[![PayPal](https://img.shields.io/badge/PayPal-00457C?style=flat&logo=paypal&logoColor=white)](https://paypal.me/ItaloLombardi)

[![Open in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=italo-lombardi&repository=Home-Assistant-EntityDistance&category=integration)
[![Add to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=entity_distance)

Track the distance between any two or more entities — people, devices, or zones — with sensors for direction, closing speed, ETA, and proximity detection. Track a whole family with a single setup.

---

## Features

- **Person-to-person, person-to-zone, device-to-zone, zone-to-zone** — any combination of `person`, `device_tracker`, `sensor`, or `zone` entities
- **Group tracking** — select 2–5 entities; all pairwise distances are tracked under one config entry (2 entities = 1 pair, 3 = 3 pairs, 4 = 6 pairs, 5 = 10 pairs)
- **Group sensors** — Settings for every group; for 3+ entities also Min Distance, Any In Proximity, All In Proximity
- **36 sensors per pair** — distance, proximity zone, proximity zone number, proximity duration, proximity rate, proximity tracking started, last seen together, today proximity time, direction, direction level, approach speed, ETA, today zone times, GPS accuracy, GPS speed, GPS heading, GPS vertical accuracy, last update, update count, entity state, today unaccounted time, altitude (per entity where applicable)
- **Proximity binary sensor** — ON when distance ≤ zone boundary, OFF when distance > zone boundary (strict, no hysteresis gap)
- **Same Zone binary sensor** — ON when both entities share the same named zone, OFF otherwise (never `unknown`)
- **Same Altitude binary sensor** — ON when absolute altitude difference ≤ threshold (default 5 m), `unknown` when either entity lacks altitude data (missing, or a no-vertical-fix `altitude: 0.0` with no valid vertical accuracy) or the pair is farther apart than the proximity zone distance
- **Reliable binary sensor** — ON when both entities have enough recent GPS fixes to meet the reliability threshold
- **Zone bucket binary sensors** — one per zone (Very Near, Near, Medium, Far, Very Far): ON while the pair's distance falls in that zone
- **Direction of travel** — approaching, diverging, or stationary
- **ETA** — estimated minutes until together, only when approaching
- **Approach speed** — convergence rate in km/h
- **Today proximity time** — total minutes together today, resets at midnight
- **Today zone times** — minutes spent in each proximity zone today (Very Near, Near, Medium, Far, Very Far)
- **Direction Level sensor** — numeric direction: -1 approaching, 0 stationary, 1 diverging
- **GPS accuracy filter** — a fix with poor accuracy invalidates the pair like a signal loss (default limit 300 m, tolerates normal mobile GPS noise)
- **Speed filter** — treat physically implausible location jumps as invalid until they become plausible; accuracy-adjusted to ignore GPS bounce in same vehicle
- **HA 2026.7 compatible** — sensors stay valid when a person is home via WiFi/BT presence scanner (zone coordinate fallback); direction, approach speed and ETA still work for a partner approaching them
- **Reliability tracking** — require a minimum number of updates (any state or attribute update of the tracker) within a sliding 30-minute window before the 'In Proximity' sensor turns ON
- **Diagnostic sensors** — GPS accuracy, last update, update count (last 30 min) per tracked entity
- **Refresh button** — force immediate mobile app location update
- **Reset proximity duration button** — zero the cumulative proximity-duration counter and start a fresh count
- **Multiple pairs** — each pair gets its own HA device; add as many as needed
- **Configurable altitude threshold** — set the maximum altitude difference for "Same Altitude" in Advanced Filters (default 5 m, range 0–100 m)
- **Vincenty distance** — uses HA's built-in ellipsoidal distance calculation, more accurate than Haversine
- **Live sensor updates** — all sensors refresh every minute even when entities don't move; duration and gap sensors stay accurate
- **State persistence** — today proximity time, zone times, and proximity duration survive HA restarts

---

## Installation

### Marketplace (Recommended)

Entity Distance is in the official Home Assistant Marketplace — no need to add a repository URL.

1. Open **Settings → Marketplace** in Home Assistant.
2. Search for **Entity Distance** and click **Install**.
3. Restart Home Assistant.

> On Home Assistant older than 2026.11 (no built-in Marketplace), install via HACS instead — search for **Entity Distance** in HACS; it is a default repository, so no custom-repository URL is needed.

### Manual

1. Copy `custom_components/entity_distance/` into your HA `config/custom_components/` directory
2. Restart Home Assistant

---

## Configuration

Go to **Settings → Devices & Services → Add Integration → Entity Distance**.

### Step 1: Select Entities

Select 2–5 entities to track. Supported types: `person`, `device_tracker`, `sensor`, `zone`.

| Field | Description |
|-------|-------------|
| Entities | Select 2 to 5 entities — all pairwise distances are tracked automatically |

For a 2-entity selection you get 1 pair. For 3 entities you get 3 pairs. For 4 entities you get 6 pairs. For 5 entities you get 10 pairs. Each pair gets its own sub-device under the group.

![Config flow step 1 — select entities](assets/screenshots/config_flow_step1_entity_select.png)

### Step 2: Distance Settings

| Field | Default | Description |
|-------|---------|-------------|
| Very Near zone limit (m) | 200 | Entities are 'Very Near' at or closer than this distance |
| Near zone limit (m) | 1000 | Entities are 'Near' at or closer than this distance |
| Medium zone limit (m) | 5000 | Entities are at 'Medium' distance at or closer than this |
| Far zone limit (m) | 20000 | Entities are 'Far' at or closer than this distance; beyond is 'Very Far' |
| Proximity alert zone | Very Near | The 'In Proximity' sensor turns ON when distance ≤ zone boundary, OFF when distance > zone boundary |

Thresholds must be strictly increasing: Very Near < Near < Medium < Far.

![Config flow step 2 — distance settings](assets/screenshots/config_flow_step2_distance_settings.png)

### Step 3: Advanced Filters (optional)

Only shown when "Configure advanced filters" is enabled in Step 2.

| Field | Default | Description |
|-------|---------|-------------|
| Max GPS error radius (m) | 300 | Maximum GPS uncertainty radius. A fix with worse accuracy is treated like a signal loss: the pair is marked invalid, its open proximity session closes, and the display grace window starts (see [Signal loss & grace window](#signal-loss--grace-window)). Set to 0 to accept all updates |
| Wait before reacting (s) | 0 | Wait this many seconds after a location update before recalculating. Updates arriving within the delay are merged into one recalculation (useful when a phone sends several fixes in a row); it does **not** suppress flapping spaced further apart than the delay. 0 = instant |
| Display grace window (s) | 900 | How long to show last-known sensor values after GPS signal is lost before reporting `unavailable`. Range: 60–3600 s |
| Max speed filter (km/h) | 1000 | Treat location updates that imply movement faster than this speed as invalid (handled like a signal loss, see above) — catches GPS teleport jumps. Speed is measured from the last time the pair distance moved beyond GPS noise, so a phone that reports rarely is not penalised; a rejected position is re-checked on every update and accepted once it becomes physically plausible. 0 = location filter off; direction, approach speed and ETA still ignore jumps above 1000 km/h |
| Only trigger when data is reliable | Off | Require enough updates (see below) before turning the 'In Proximity' sensor ON |
| Updates required for reliability | 3 | Number of updates (any state or attribute update of the tracker, not only a new position) each tracked entity must send within the last 30 minutes (a sliding window) before data is considered reliable. This is a plain count — updates are not checked for being consecutive or consistent with each other. Each update stops counting 30 minutes after it arrived, so a slow tracker drops back to unreliable as soon as fewer than that many updates remain inside the last 30 minutes |
| GPS silence before freeze (s) | 600 | If all tracked entities stop sending GPS updates for this long, proximity state is frozen. Range: 60–3600 s |
| Proximity freeze duration (s) | 60 | How long to hold proximity state frozen after GPS silence is detected. Range: 0–300 s |
| Max vertical GPS error (m) | 0 (off) | When above 0, a GPS altitude is dropped (altitude sensors show `unknown`) if the device's vertical GPS error exceeds this value. Does not apply to the HA instance elevation used as the `home` fallback. Range: 0–500 m |
| Same altitude threshold (m) | 5 | Maximum altitude difference for the Same Altitude binary sensor to turn ON. 0 = exact same altitude only. Range: 0–100 m |

![Config flow step 3 — advanced filters](assets/screenshots/config_flow_step3_advanced_filters.png)

All settings can be changed after setup via **Configure** on the integration card.

---

## Entities

Each configured group creates one HA device (the group) with per-pair sub-devices. A person/device pair creates 46 entities (36 sensors + 10 binary sensors). A 2-entity group therefore creates 49 entities (46 + 1 group Settings sensor + 2 buttons). A 3-entity group creates 138 pair entities + 4 group sensors + 2 buttons. Pairs involving a zone have fewer (no GPS speed, heading or vertical accuracy sensors for person-zone pairs; zone-zone pairs only get the sensors listed under [Zone Support](#zone-support)).

| Group size | Pairs | Total entities (approx) |
|-----------|-------|------------------------|
| 2 | 1 | 46 + 1 group + 2 buttons = 49 |
| 3 | 3 | 138 + 4 group + 2 buttons |
| 4 | 6 | 276 + 4 group + 2 buttons |
| 5 | 10 | 460 + 4 group + 2 buttons |

> **Units:** the distance, altitude and speed sensors report metres and km/h, but Home Assistant shows them in the unit system of the user (US customary shows ft/mi and mph). The m and km/h values in the tables below and any numeric threshold in your automations (`numeric_state`, `above`/`below`) apply to the sensor's *display* unit. Set the sensor's unit in its entity settings to m / km/h, or convert in a template - see the note at the top of [AUTOMATION_EXAMPLES.md](AUTOMATION_EXAMPLES.md). The zone limits you configure are always in metres.

### Pair Sensors

| Entity | Description | Device Class |
|--------|-------------|--------------|
| Distance | Distance between entities in meters | `distance` |
| Proximity Zone | Very Near / Near / Medium / Far / Very Far | `enum` |
| Proximity Zone Number | Numeric zone number: 1 (Very Near) to 5 (Very Far) | — |
| Proximity Duration | Total time entities have been within proximity distance — live, includes the current open session | `duration` |
| Proximity Tracking Started | Timestamp when tracking began for this pair (set at first setup; re-stamped by the Reset Proximity Duration button) | `timestamp` |
| Proximity Rate | Percentage of tracked time spent in proximity | `%` |
| Last Seen Together | Timestamp of the most recent moment the pair was in proximity. Updated on every in-proximity tick, so it reads "just now" / seconds ago while together; holds the last proximity timestamp after separation. `unknown` if the pair has never been in proximity. | `timestamp` |
| Today Proximity Time | Total minutes together today — resets at midnight | `duration` |
| Today Very Near Time | Minutes spent Very Near today | `duration` |
| Today Near Time | Minutes spent Near today | `duration` |
| Today Medium Time | Minutes spent at Medium distance today | `duration` |
| Today Far Time | Minutes spent Far today | `duration` |
| Today Very Far Time | Minutes spent Very Far today | `duration` |
| Direction | Approaching / Diverging / Stationary | `enum` |
| Direction Level | Numeric direction: -1 approaching, 0 stationary, 1 diverging | — |
| Approach Speed | Convergence or separation rate in km/h (`sensor.<pair>_approach_speed`); the cards label it "Diverging speed" when the pair is separating. See [Approach Speed](#approach-speed) | `speed` |
| Estimated Arrival Time | Minutes until together (only when approaching at 1 km/h or more) | `duration` |
| GPS Accuracy (Name A) | GPS fix accuracy of entity A in meters | `distance` |
| GPS Accuracy (Name B) | GPS fix accuracy of entity B in meters | `distance` |
| GPS Speed (Name A) | GPS-reported ground speed of entity A in km/h (unit auto-detected, see below). Shows `0` when the tracker reports zero speed; `unknown` when the tracker does not provide speed, or the unit is not yet known | `speed` |
| GPS Speed (Name B) | GPS-reported ground speed of entity B in km/h | `speed` |
| GPS Heading (Name A) | GPS compass bearing of entity A (0–360°, clockwise from North). A reported course of `0` is shown as `0`; `unknown` when the tracker does not provide a (valid) course | — |
| GPS Heading (Name B) | GPS compass bearing of entity B | — |
| GPS Vertical Accuracy (Name A) | Vertical GPS accuracy of entity A in meters. Qualifies altitude readings — typical consumer GPS ±10–30 m | `distance` |
| GPS Vertical Accuracy (Name B) | Vertical GPS accuracy of entity B in meters | `distance` |
| Altitude (Name A) | Altitude of entity A in metres. Read from source device tracker for `person.*` entities | — |
| Altitude (Name B) | Altitude of entity B in metres | — |
| Elevation Difference | Signed altitude difference B−A in metres. Positive = B is higher. Includes `altitude_a_m`, `altitude_b_m`, and `altitude_threshold_m` attributes | — |
| Last Update (Name A) | Timestamp of the last state or attribute update received from entity A (any update counts, including attribute-only ones such as battery level; for a zone, only occupancy changes) | `timestamp` |
| Last Update (Name B) | Timestamp of the last state or attribute update received from entity B (any update counts, including attribute-only ones such as battery level; for a zone, only occupancy changes) | `timestamp` |
| Update Count Last N min (Name A) | State or attribute updates received in the last N minutes (sliding window, N = 30 by default) for entity A — not only position changes; `unknown`/`unavailable` do not count. For a zone, only occupancy (state) changes count | — |
| Update Count Last N min (Name B) | State or attribute updates received in the last N minutes (sliding window) for entity B — not only position changes; `unknown`/`unavailable` do not count. For a zone, only occupancy (state) changes count | — |
| State (Name A) | State of entity A (e.g. home, not_home, zone name). `unavailable` once the pair is invalid and outside the display grace window. See [State](#state-entity-a--b) | — |
| State (Name B) | State of entity B — same rules as State (Name A) | — |
| Today Unaccounted Time | Today's elapsed minutes minus sum of bucket times — captures invalid ticks (GPS unavailable, filters, resync hold) and pre-setup time on install day; HA downtime is credited to the current zone bucket after a restart, see [Today Unaccounted Time](#today-unaccounted-time) | `duration` |
| Settings | Diagnostic snapshot: proximity threshold, zone boundaries, debounce. State: `proximity ≤ Xm (zone) · zones vn/n/m/f · debounce Xs`. Full config in attributes; the per-pair sensor also carries `entity_a` / `entity_b`, which the Lovelace cards use to discover pairs (it stays available when the distance sensor goes unavailable) | — |

> GPS Accuracy, GPS Speed, GPS Heading, GPS Vertical Accuracy, Last Update, and Update Count are diagnostic sensors — they are enabled and recorded, and appear under the **Diagnostic** section of the device page (they are left out of auto-generated dashboards).

### Binary Sensors (per pair)

| Entity | Description | Device Class |
|--------|-------------|--------------|
| In Proximity | ON when entities are within the selected proximity zone (or closer), OFF when distance > zone boundary | `presence` |
| Same Zone | ON when both entities are in the same named zone (e.g. both `home`), OFF otherwise. Never `unknown` — when either side is `not_home` / `unknown` / `unavailable`, the pair is not in the same zone so the sensor is OFF | — |
| Reliable | ON when both entities have enough recent GPS updates to meet the reliability threshold | — |
| Approaching | ON while the pair's direction is Approaching, OFF otherwise; `unknown` when direction is unknown | — |
| Same Altitude | ON when absolute altitude difference ≤ threshold (default 5 m) and entities are within the proximity zone distance. Unknown when altitude data is unavailable (missing, or `altitude: 0.0` with no valid vertical accuracy) or entities are farther apart than the proximity threshold. When an entity's state is `home` and GPS altitude is unavailable, the HA instance elevation (Settings → System → General) is used as a fallback. Registered for all pair types including zone pairs | — |
| Very Near | ON while the pair's current distance falls in the Very Near zone | — |
| Near | ON while the pair's current distance falls in the Near zone | — |
| Medium | ON while the pair's current distance falls in the Medium zone | — |
| Far | ON while the pair's current distance falls in the Far zone | — |
| Very Far | ON while the pair's current distance falls in the Very Far zone | — |

> `Same Zone` and `Approaching` are not created for zone-zone pairs.

> Altitude sensors show `unknown` when GPS altitude is unavailable, and `Same Altitude` also when the pair is outside the proximity zone distance. A tracker reporting `altitude: 0.0` with no valid vertical accuracy is treated as a no-vertical-fix (2D-only) signature and dropped rather than read as a sea-level reading; a genuine `0.0` carrying a valid vertical accuracy is kept. For `person.*` entities, altitude and GPS speed/heading/vertical accuracy are automatically read from the active source device tracker — these sensors now work correctly for person entities without any extra config.

### Group Sensors

`Settings` exists for every group (including 2-entity groups); the others are only created for 3+ entities.

| Entity | Description | Device Class |
|--------|-------------|--------------|
| Min Distance (3+ entities) | Smallest distance across all pairs in the group | `distance` |
| Any In Proximity (3+ entities) | ON when any pair is in proximity | `presence` |
| All In Proximity (3+ entities) | ON when every pair is in proximity | `presence` |
| Settings | Diagnostic snapshot for the group: zone boundaries, proximity zone, debounce | — |

### Button

| Entity | Description |
|--------|-------------|
| Refresh Location | Sends a silent push notification to request an immediate location update from both entities (iOS and Android) |
| Reset Proximity Duration | Zeroes the cumulative proximity-duration total for every pair in the group and restarts the count from now. Today/zone-time sensors are unaffected (they reset at midnight) |

![Pair device card — all entities](assets/screenshots/device_card_entities.png)

---

## Database & Recorder

Each pair creates many sensors, and the daily-duration sensors carry long-term
statistics (`state_class=measurement`) so you can chart time-together over days.
On large groups (many pairs) this can add up in the recorder database.

Categorical, diagnostic, and high-churn sensors (Distance, Direction, Closing
Speed, ETA, GPS Accuracy, Update Count, Proximity Rate, Bucket Level) carry
**no** long-term statistics — they only keep normal state history. So the
`statistics` / `statistics_short_term` tables are driven only by the
daily-duration sensors (Proximity Duration, Today Proximity Time, Today Zone
Times, Today Unaccounted Time, Min Distance).

If you don't chart those and want to minimise database growth, exclude the
domain (or specific entities) from the recorder in `configuration.yaml`:

```yaml
recorder:
  exclude:
    entities:
      # Drop long-term stats + history for sensors you don't need charted:
      - sensor.alice_bob_today_proximity_time
      - sensor.alice_bob_proximity_duration
    # Or exclude all Today-time sensors (Today Proximity / Zone / Unaccounted Time):
    # entity_globs:
    #   - sensor.*_today_*_time
```

Excluding is per-entity and reversible — the sensors still work live in the UI
and automations; only their recorded history/statistics are dropped.

---

## Proximity Zone Thresholds

Default thresholds (configurable via **Configure** on the integration card):

| Zone | Default Distance | Level |
|------|-----------------|-------|
| Very Near | ≤ 200 m | 1 |
| Near | ≤ 1000 m | 2 |
| Medium | ≤ 5 km | 3 |
| Far | ≤ 20 km | 4 |
| Very Far | > 20 km | 5 |

The **Proximity Zone Number** sensor exposes the same information as a number (1–5), useful for automations that compare or threshold on zone level without working with strings (`sensor.<pair>_proximity_zone_number`).

---

## Sensor Calculations

How each computed sensor value is derived:

### Distance

Uses Home Assistant's built-in Vincenty formula (ellipsoidal earth model) on the `latitude` and `longitude` attributes of both entities. More accurate than Haversine for long distances.

### Altitude

Reads the `altitude` attribute (metres, WGS-84) directly from each entity's source. For `person.*` entities, the integration automatically reads from the active source device tracker (`person.attributes.source`) — altitude and all GPS attributes now work correctly for person entities without extra config. Values are bounds-checked to −500–15 000 m; out-of-range readings are treated as `unknown`.

**Home zone fallback:** when an entity's state is `home` and no GPS altitude is available (e.g. iCloud or network-based trackers that don't report altitude), the HA instance elevation from Settings → System → General is substituted. Set that value accurately during onboarding for best results.

**Elevation Difference** is computed as B−A (positive = B is higher). **Same Altitude** turns ON when `|elevation difference| ≤ threshold` (default 5 m, configurable 0–100 m in Advanced Filters).

> **Android vs iOS altitude.** Android may report an ellipsoid-based altitude (height above the WGS-84 ellipsoid), while iOS and the Home Assistant elevation use height above sea level. The difference (geoid separation) can be tens of metres — about 60 m was seen in Ireland — so **Same Altitude** between an Android and an iOS device can be wrong. It can also flip when a device's vertical accuracy is 0: that fix is then dropped and an at-home device falls back to the Home Assistant elevation, which may be on the other datum.

> **GPS vertical accuracy caveat.** Vertical GPS accuracy is typically ±10–30 m — 3–5× worse than horizontal. Two people on the same floor can show 5–20 m altitude difference. Use thresholds ≥ 30 m in automations to avoid false triggers. The 2D Vincenty distance calculation is unchanged — altitude is separate data only.

### GPS Speed, Heading & Vertical Accuracy

These are **diagnostic sensors** (shown under the **Diagnostic** section of the device page, enabled by default). They expose raw GPS telemetry from each entity's device tracker:

- **GPS Speed** — ground speed in km/h from the `speed` attribute. Shows `0` when the tracker reports zero speed (stationary); `unknown` when the attribute is not reported (or invalid, e.g. negative). Home Assistant gives `speed` no unit, so the unit is handled automatically: Companion app trackers report m/s and are converted; for any other source (GPSLogger, Traccar, …) the unit is learned from the tracker's own movement (m/s vs km/h) after about 8 position updates while it travels, and the sensor stays `unknown` until then or if the unit can't be told apart (e.g. knots or mph). The unit is re-learned after a restart.
- **GPS Heading** — compass bearing 0–360° (clockwise from North) from the `course` attribute. `unknown` when the attribute is not reported (or invalid, e.g. negative); a reported `0` is shown as `0`.
- **GPS Vertical Accuracy** — vertical GPS fix quality in metres from the `vertical_accuracy` attribute. Use this to qualify altitude readings: an elevation difference is only meaningful when both vertical accuracies are low.

**Platform availability:** the Companion apps (iOS and Android) include `speed` and `course` only while the device has a valid value for them (for example not while stationary or without a recent movement fix), and `vertical_accuracy` may be absent too. When an attribute is missing, GPS Speed / GPS Heading / GPS Vertical Accuracy are `unknown`. This is normal and expected. A zone side has no GPS attributes, so its GPS Accuracy is `unknown` as well.

**Person source fallback:** For `person.*` entities, all GPS attributes are automatically read from the active source device tracker. Previously these sensors always showed `unknown` for person entities.

> No `state_class` — these are diagnostic, not charted in energy/history dashboards.

### Direction

Direction compares the distance at the **last real GPS fix** with the distance at the current fix (not the previous 1-minute timer tick). Fixes less than 5 s apart are ignored — the interval keeps accumulating until a fix spans at least 5 s — and timer ticks without a new fix leave the last direction unchanged.

- `|Δdistance| ≥ noise_threshold`, `Δdistance < 0` → **Approaching**
- `|Δdistance| ≥ noise_threshold`, `Δdistance > 0` → **Diverging**
- `|Δdistance|` below half the threshold (or below walking pace, ~1 km/h, if that is larger) for about 1 minute → **Stationary**. A move in the direction already shown only has to beat walking pace until it spans 3 of the moving phone's own fix intervals, so a slow walker with sparse low-accuracy fixes (e.g. 3 km/h, a fix per minute, 65 m accuracy) stays Approaching instead of dropping to Stationary on each fix

The threshold is computed per fix from the actual GPS accuracy of both devices: `max(15 m, noise_budget × 0.5)` where `noise_budget` = sum of all four accuracy values (previous + current fix for each entity). Two phones with 10 m accuracy → noise budget 40 m → threshold 20 m. Two phones with 100 m accuracy → noise budget 400 m → threshold 200 m → GPS jitter is absorbed.

- **Stationary needs about 1 minute without movement** (up to ~2 with noisy GPS). A smaller move does not reset the baseline, so small moves add up: a walker with GPS fixes every few seconds, or with sparse low-accuracy fixes, reaches the threshold after a few fixes instead of reading Stationary on each one. With frequent fixes on poor accuracy (about 40–65 m on both phones) a slow walk can still read Stationary, because the move per minute stays inside the GPS noise. Short stops (a traffic light) stay Approaching/Diverging. In turn, after a real stop Direction, Approach Speed and ETA keep their last moving values for about 1 minute before switching to Stationary; if the mover's phone goes quiet after parking while the other phone keeps reporting, up to 3 of the mover's fix intervals (at most 3 minutes, see the next point).
- **The still partner's fix does not end a move.** While one person is moving and the other is not, an update from the still phone keeps the current direction (or a move still waiting for confirmation, see below) for up to 3 times the interval of the update that last showed the mover moving (at most 3 minutes), because the mover's motion since its last fix is not yet visible. When the mover sends fixes in quick bursts (less than 5 s apart), the still phone's update is not credited with the mover's burst displacement, so the speed stays the mover's.
- **A change of direction is confirmed** to suppress indoor GPS flicker: a move of at least 4 × the threshold commits immediately (the 10 m accuracy example above: 80 m or more); a smaller move must be seen on two consecutive fixes in the same direction, until then Direction shows Stationary. After a Home Assistant restart it is not known who was moving, so a small move must be confirmed the same way even in the restored direction.

A move implying more than the speed limit (default 1000 km/h) is treated as a GPS teleport: Direction, Approach Speed and ETA go `unknown` for that fix and the baseline restarts. When **both** sides of a pair are in a zone (e.g. everyone home), there is no relative motion to measure, so Direction reports **Stationary** and Approach Speed `0` rather than unknown.

When **exactly one** side is home via a presence scanner (WiFi/BT, no GPS coordinates — the position is the zone centre), that side is treated as a fixed point: Direction, Approach Speed and ETA work against the other side's GPS, so "someone is driving toward a person who is home" is tracked normally. If a side switches between GPS and scanner (the coordinates jump between a GPS fix and the zone centre), the baseline restarts and Direction stays `unknown` for that update.

### Approach Speed

```
closing_speed_km/h = |Δdistance_m| / Δtime_s × 3.6
```

The raw rate of change of the pair distance, computed per real GPS fix against the same baseline fix Direction uses (at least 5 s earlier; small moves accumulate over a longer window, see [Direction](#direction)). GPS jitter is kept out by the direction threshold rather than subtracted from the speed. It is `0` when Direction is Stationary, and keeps its last value between fixes — so after a stop it can lag for about 1 minute until Direction turns Stationary. It is also reported while diverging and then represents the rate of separation.

The speed is the change of the pair distance over the time between real fixes. Time is taken from when each fix arrived, not from when the (debounced) recalculation ran, so a debounce delay does not skew it. Each device's own share of the distance change is divided by that device's own interval (from its fix in the baseline to its latest fix), and the two rates are added. So a phone that was silent for minutes is not divided by the seconds since the other phone's last fix, the still partner's update does not stretch the mover's interval, a parked phone's GPS noise does not slow the other person's speed, and when both people move the speed is their true closing rate even if one phone reports much more often than the other. A move within a device's GPS accuracy (a parked phone's jitter) is spread over at least the whole measuring interval, so a phone reporting every 1–2 s does not swing the other person's speed, and a 1–2 s tracker's step waits until its interval reaches 5 s. When the per-device rates disagree with the measured distance change about the sign (one phone reports much less often than the other, so its share is old), Direction follows the distance change and Approach Speed / ETA are `unknown` for that update. It can still spike for one update when a phone's fixes arrive late or in bursts (for example after poor GPS: a long gap, then a quick second fix that carries the whole displacement). Lowering **Max speed (km/h)** to a realistic ground speed (for example 250 for road-only use) turns such an implausible update into `unknown`. An update repeating exactly the same coordinates, as some cloud trackers do, does not restart the speed measurement: it still counts for Last Update and Update Count, but the next real position is measured over the whole time since the previous real one (so a single bad position arriving after a long run of identical re-sends is also measured over that long time and is less likely to be rejected by Max speed). After a Home Assistant restart the first fix of each device only seeds the baseline: Approach Speed and ETA stay `unknown` for that one fix (Direction is still reported).

### Estimated Arrival Time (ETA)

```
eta_minutes = current_distance_m / closing_speed_m/s / 60
```

**Only populated when direction is Approaching and closing speed is at least 1 km/h**; below that (walking-pace GPS jitter) ETA is `unknown` while Approach Speed still shows the value. `None` on the first update, when stationary, or when diverging. Assumes constant speed — no traffic or route awareness. Values are capped at 1440 minutes (24 h), so a flat 1440 means "1 day or more" rather than a real estimate. The sensor also exposes an `eta_status` attribute (`approaching` / `not_approaching` / `stationary`) so a card can show why there is no ETA (`approaching` with no ETA means the approach is below 1 km/h or its speed is not yet known).

### Proximity Duration

Each completed proximity session (exit − entry) is added to a running total when the pair leaves proximity or becomes invalid. The sensor adds the currently open session live, so the value grows while `In Proximity` is ON. Displayed in minutes. (The per-tick accumulation below applies only to the Today counters.)

### Today Proximity Time / Today Zone Times

On each update, `elapsed = now − prev_calc_time` is added to the matching bucket. All today counters reset to zero at midnight local time.

### Update Count (Last 30 min)

Sliding-window counter. It is the number of updates for that entity that arrived in the last 30 minutes (1800 s); each update stops counting exactly 30 minutes after it arrived, so the value falls one by one as old updates age out (it also decays on the 1-minute refresh when no new update arrives) and never resets to 0 at a window boundary. Any state or attribute update of the tracker counts (attribute-only updates such as battery level included), `unknown`/`unavailable` do not; for a zone, only occupancy changes count. Reliable therefore measures that the device is actively reporting, not that every update carried a new position. Reliable is ON when both entities have at least the configured number of updates in the last 30 minutes (zones always pass).

For `person.*` entities, Last Update, Update Count and Reliable follow only changes of the **person entity's own** state or attributes, not of its underlying device tracker. A stationary phone can therefore show an old Last Update and Reliable `off` without any fault. Zone entities do emit state changes (when their occupancy changes), so a zone side's Update Count and Last Update are populated. A zone's Update Count and Last Update follow only occupancy changes, not attribute-only writes (at boot HA re-adds every tracker to `zone.home` one by one). The zone side is still treated as always reliable.

### In Proximity (Binary Sensor)

ON when `distance ≤ proximity zone boundary`, OFF when `distance > proximity zone boundary` (strict, no hysteresis gap). The active zone is selected at setup.

### State (Entity A / B)

Mirrors `hass.states[entity_id].state` for person, device_tracker and sensor entities (`home`, `not_home`, a zone name, …). For `zone.*` entities the state is rewritten the way device trackers report it: `zone.home` → `home`, any other zone → its friendly name (instead of the occupant count). The sensor is `unavailable` once the pair is invalid and outside the display grace window, even if HA still reports a normal state for the entity.

### Today Unaccounted Time

```
unaccounted_minutes = ((now − today_midnight).total_seconds() − sum(today_zone_seconds)) / 60
```

Measures how many minutes of today are not credited to any zone bucket. Typically caused by the pair being invalidated (GPS unavailable, accuracy filter, speed filter, resync hold) or — on day 1 — by setup happening after midnight (tracking starts mid-day, so the pre-setup hours are legitimately unaccounted by definition).

**Home Assistant downtime is mostly not unaccounted.** The last calculation time is saved and restored, so after a restart the gap since that saved time is credited to a zone bucket: the bucket of the first valid reading, or — if the pair was in proximity when HA stopped — the last saved bucket, together with Proximity Duration and Today Proximity Time. After a restart on a later day the credit starts at midnight. Only invalid ticks, hours before the pair was set up, and any time before the saved timestamp stay unaccounted (a pair that was not in proximity and whose first reading after the restart is invalid gets nothing credited for the downtime). This is intentional (since v0.2.5): the pair is assumed to have stayed where it was last seen.

### Live Updates

All sensors refresh on a 1-minute timer tick even when entities don't move. This keeps duration and gap sensors accurate between GPS updates. Entity state changes also trigger an immediate recalculate (debounced by the configured delay).

### Signal loss & grace window

When a pair briefly loses a valid GPS fix (a blip, a tunnel, an idle phone), its
sensors keep showing the **last known value** for the configured grace window
(default 15 minutes, configurable 1–60 min) instead of flipping straight to
`unavailable`. After that window these report `unavailable`: Distance, Proximity Zone, Proximity Zone Number, Direction, Direction Level, Approach Speed, Estimated Arrival Time, Altitude, Elevation Difference, the GPS Accuracy / Speed / Heading / Vertical Accuracy sensors, State (Name A/B), and the per-pair binary sensors In Proximity, Reliable, the distance buckets, Same Altitude and Approaching. The time and bookkeeping sensors stay available and keep their value: Proximity Duration, Proximity Tracking Started, Proximity Rate, Last Seen Together, Today Proximity / Zone / Unaccounted Time, Last Update and Update Count (and the group Settings and Minimum Distance sensors, plus Same Zone). This prevents intermittent
flicker. Staleness is still visible via the **Last Update** sensor and the
**Reliable** binary sensor. The grace window is configurable in Advanced Filters
(`grace_window_s`, default 900 s). No proximity time is credited while a pair is
stale. The last distance/direction/speed/ETA are also restored after a Home
Assistant restart, so sensors show their last value immediately rather than
waiting for the next GPS fix.

---

## Events

> **No bus events.** As of v0.3.0 the integration emits **zero** events on the HA event bus. Every signal an automation needs is exposed as a sensor or binary_sensor — drive automations off `platform: state` triggers, which are HA-native, work in the visual editor, and do not pollute the recorder `events` table.

### Trigger replacements

| Pre-v0.3.0 event | Use this instead |
|---|---|
| `entity_distance_enter` | `binary_sensor.<pair>_in_proximity` going `off → on` |
| `entity_distance_leave` | `binary_sensor.<pair>_in_proximity` going `on → off` |
| `entity_distance_enter_unreliable` | `binary_sensor.<pair>_in_proximity` `off → on` while `binary_sensor.<pair>_reliable` is `off` (e.g. as a `condition:`) |
| `entity_distance_update` | `sensor.<pair>_distance` state change (or any per-pair sensor) |

The `reliable` flag that used to ride in the event payload is now a dedicated `binary_sensor.<pair>_reliable` — on when both sides have submitted at least `min_updates_reliable` updates (any state or attribute update) in the last 30 minutes (sliding window).

### Migrating an existing `entity_distance_*` automation

```yaml
# Old (v0.2.x) — no longer works
trigger:
  - platform: event
    event_type: entity_distance_enter

# New (v0.3.0) — sensor state-change trigger
trigger:
  - platform: state
    entity_id: binary_sensor.alice_bob_in_proximity
    from: "off"
    to: "on"
```

---

## Automation Ideas

See **[AUTOMATION_EXAMPLES.md](AUTOMATION_EXAMPLES.md)** for ready-to-use automations
— proximity alerts, approach-based lighting, ETA announcements, separation warnings,
reliability gating, and daily summaries.

---

## Lovelace Cards

The integration ships three custom Lovelace cards, automatically registered as resources when the integration loads.

> **Card behaviour notes:** tapping a node (group card) or an avatar (avatar card) opens Home Assistant's more-info dialog for that entity itself (person, device tracker or zone), not for the pair. The cards' own UI text is English-only and does not follow the Home Assistant language; entity states are shown as `Home` / `Away` (or the zone name).
>
> **Duplicate pairs (known limitation):** if two config entries contain the same pair of entities, Home Assistant gives the second entry's entities `_2`-suffixed entity IDs, and the cards cannot discover them. Avoid configuring the same pair twice, or rename the entity IDs back to the plain suffixes.

> **Entity IDs and Home Assistant language:** the cards find sibling entities by their English entity_id suffix (`sensor.<pair>_distance`, `_proximity_zone`, `_approach_speed`, …). New entities are always registered with English entity IDs, whatever the Home Assistant language. Entities registered by an older version on an instance whose language builds entity IDs from translated names (for example German or Spanish) keep their translated IDs; rename those entity IDs to the English suffixes (or remove and re-add the integration) for the cards to find them.

### Entity Distance — Pair Card (`entity-distance-pair-card`)

A data-focused card showing distance, direction, proximity status, and stats.

```yaml
type: custom:entity-distance-pair-card
slug: italo_home        # auto-detected from dropdown in the visual editor
```

`slug` identifies the pair: it is the pair's Distance sensor entity_id without the `sensor.` prefix and the `_distance` suffix (e.g. `sensor.italo_home_distance` → `italo_home`). Find it under **Developer Tools → States**; the visual editor fills it in for you.

**All options:**
```yaml
type: custom:entity-distance-pair-card
slug: italo_home
title: ""                     # optional custom title
show_distance: true
show_direction: true
show_zone: true               # proximity zone label
show_proximity_badge: true    # In Proximity / Not in Proximity badge
show_speed: true              # approach speed
show_eta: true                # ETA (only when approaching)
show_altitude: false          # altitude row (opt-in; requires device_tracker GPS)
show_proximity_duration: false
show_today_time: true         # time together today
show_last_seen: false
show_today_zone_times: false  # time per zone (Very Near, Near, …)
show_entity_states: true      # current state of each person (Home / Away / zone)
show_proximity_rate: false    # % of tracked time spent together
show_unaccounted_time: false  # minutes today with no GPS data
show_gps_accuracy: false
show_last_update: false
show_update_count: false      # update count last 30 min
show_settings: false          # proximity settings summary (threshold, debounce, zones)
compact: false
```

### Entity Distance — Avatar Card (`entity-distance-avatar-card`)

A people-focused card with entity avatars side-by-side.

```yaml
type: custom:entity-distance-avatar-card
slug: italo_home
entity_a: person.italo        # optional: for avatar lookup
entity_b: person.dercy        # optional: for avatar lookup
```

**All options:**
```yaml
type: custom:entity-distance-avatar-card
slug: italo_home
entity_a: person.italo
entity_b: person.dercy
title: ""
show_direction: true
show_zone: true
show_proximity_badge: true
show_speed: true
show_eta: true
show_altitude: false          # altitude row (opt-in; requires device_tracker GPS)
show_today_time: true
show_proximity_duration: false
show_last_seen: false
show_entity_states: true      # current state of each person (Home / Away / zone)
show_proximity_rate: false    # % of tracked time spent together
show_unaccounted_time: false  # minutes today with no GPS data
show_settings: false          # proximity settings summary (threshold, debounce, zones)
compact: false
```

The visual editor (pencil icon in Lovelace) shows a dropdown of all configured pairs and checkboxes for each option — no YAML editing required.

### Entity Distance — Group Card (`entity-distance-group-card`)

A force-directed SVG graph showing all entities in a group as circles connected by labeled lines. Lines are colored by proximity zone and glow when entities are in proximity. Each line shows the distance, a direction arrow (↑ diverging, ↓ approaching, • stationary), and the zone name. Tap a line to open the HA more-info panel for that pair's distance sensor.

```yaml
type: custom:entity-distance-group-card
entities:
  - person.italo
  - person.dercy
  - zone.home
  - device_tracker.kia_xceed
title: ""           # optional, defaults to entity names joined with ·
fixed_layout: true  # equal spacing regardless of real distance (default)
hidden_entities: [] # entity IDs to hide from graph
pair_settings:
  "person.dercy,person.italo":  # sorted alphabetically
    show_distance: true
    show_zone: true
node_settings:
  person.italo:
    show_name: true
    show_state: true
    label_position: above  # above | below | auto (default: auto)
  person.dercy:
    label_position: below
```

**Options:**

| Option | Default | Description |
|--------|---------|-------------|
| `entities` | required | List of entity IDs to show in the graph — 2 or more (5 is the supported maximum for the grid layouts; with more, nodes are placed on a circle) |
| `title` | `""` | Card title; defaults to entity friendly names joined with `·` |
| `fixed_layout` | `true` | Equal edge lengths regardless of real distance |
| `hidden_entities` | `[]` | Entity IDs to hide — their nodes and all connecting lines are removed; hidden pairs are excluded from the badge count |
| `pair_settings` | `{}` | Per-pair overrides, keyed by sorted entity ID pair (`"entity_a,entity_b"`). Each entry supports `show_distance` (bool) and `show_zone` (bool) |
| `show_state` | `true` | Show the entity state label (Home, Away, …) on all nodes; override per node via `node_settings` |
| `node_settings` | `{}` | Per-node label overrides, keyed by entity ID. Each entry supports `show_name` (bool), `show_state` (bool), and `label_position` (`above` \| `below` \| `auto`) |

**Layout behaviour:**

Nodes are placed in a grid based on entity count: 2 = vertical pair, 3 = triangle, 4 = 2×2 grid, 5 = 3-row with center middle node. Node labels default to `auto` position (centroid-based detection); use `label_position: above` or `below` in `node_settings` for stable explicit placement. When `fixed_layout: true` (default), no idle animation plays — nodes settle once into an equal-spacing layout based on the grid.

The visual editor auto-discovers available groups from hass.states and presents them in a dropdown — no manual entity ID entry required. Use the editor's entity list to reorder nodes, toggle per-entity visibility (eye icon), set the title, enable equal spacing, configure per-node label settings, and configure per-pair distance and zone label visibility.

![Entity Distance — Group Card](assets/screenshots/lovelace_entity_distance_group_card.png)

If auto-registration fails (e.g. YAML-only Lovelace mode), add manually:

```yaml
resources:
  - url: /entity_distance/entity-distance-pair-card.js?0.5.2
    type: module
  - url: /entity_distance/entity-distance-avatar-card.js?0.5.2
    type: module
  - url: /entity_distance/entity-distance-group-card.js?0.5.2
    type: module
```

![Entity Distance — Pair Card](assets/screenshots/lovelace_entity_distance_card.png)

![Entity Distance — Avatar Card](assets/screenshots/lovelace_entity_distance_people_card.png)

---

## Zone Support

Zones (`zone.*`) are supported as either entity in a pair:

- Zones use `latitude`/`longitude` attributes and are fixed points — the GPS accuracy filter does not apply to the zone itself, but the speed filter still checks the other entity's jumps against the zone centre (a person's GPS teleport is rejected)
- Person-to-zone: direction and ETA work normally (a person at home via a presence scanner counts as a fixed point at the zone centre, so a partner approaching them gets direction and ETA too; the speed filter is skipped for that scanner side because it has no GPS fix)
- Zone-to-zone: distance is static, so only the Distance, Proximity Zone, Proximity Zone Number, Altitude, Elevation Difference and Settings sensors (plus the In Proximity, Reliable, Same Altitude and zone bucket binary sensors) are created — no Direction, Approach Speed, ETA, Same Zone or Approaching

> Movement below the per-fix noise threshold (15 m minimum, rising with GPS accuracy) for about 1 minute is classified as stationary; smaller moves add up — see [Direction](#direction).

---

## Contributing

Contributions welcome!

1. Fork the repository
2. Create a feature branch: `git checkout -b feature/my-feature`
3. Commit with clear messages
4. Open a Pull Request against `main`

### Development Setup

Requires Python 3.14.2+ (the test dependency, `pytest-homeassistant`, requires it). Do not install it alongside the retired `pytest-homeassistant-custom-component`.

```bash
git clone https://github.com/italo-lombardi/Home-Assistant-EntityDistance.git
cd Home-Assistant-EntityDistance
uv venv .venv -p 3.14
uv pip install --python .venv/bin/python -r requirements_test.txt
source .venv/bin/activate
```

### Running Tests

```bash
python -m pytest tests/ -v
```

The suite enforces 100% line+branch coverage, so running a single test file reports a coverage failure; add `--no-cov` for partial runs.

### Guidelines

- Follow [Home Assistant integration development guidelines](https://developers.home-assistant.io/)
- Add translations for any new user-facing strings
- Write tests for new functionality
- Keep PRs focused — one feature or fix per PR

---

## Inspiration

Inspired by [HA-Member-Adjacency](https://github.com/1bobby-git/HA-Member-Adjacency). Entity Distance is a full rewrite with direction/speed/ETA sensors, diagnostic entities, full test coverage, CI/CD, and HACS submission.

---

## Sibling integrations

Other Home Assistant integrations by the same author:

| Integration | Description |
|-------------|-------------|
| [Entity Availability](https://github.com/italo-lombardi/Home-Assistant-EntityAvailability) | Monitor entity availability by group — tracks offline entities, availability history, and degraded states with a custom dashboard card |
| [Entity Guard](https://github.com/italo-lombardi/Home-Assistant-EntityGuard) | Enforce entity state via declarative rules — replaces hand-written auto-off / auto-lock / kill-switch automations |
| [Entity State Tracker](https://github.com/italo-lombardi/Home-Assistant-EntityStateTracker) | Tracks time-in-state and transitions across time frames — per-state breakdowns and compliance scoring, with a custom card |
| [Fuel Compare](https://github.com/italo-lombardi/Home-Assistant-FuelCompare) | Live fuel prices from 36 providers across 30 countries |
| [WashWise](https://github.com/italo-lombardi/Home-Assistant-WashWise) | Decide whether to wash your car, bike, or solar panels based on the weather forecast — verdict, 0–100 score, and per-day breakdown |
| [DashSnap](https://github.com/italo-lombardi/DashSnap) | Record or screenshot any web page via headless Chromium — HA dashboards, Grafana, public pages; HA Add-on or Docker |
| [DashSnap Integration](https://github.com/italo-lombardi/DashSnap-Integration) | Trigger DashSnap recordings and screenshots from HA automations and scripts |

---

## License

This project is licensed under the GNU General Public License v3.0. See the [LICENSE](LICENSE) file for details.

> This is an unofficial integration not affiliated with Home Assistant.
