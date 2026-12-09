// Unit tests for the pure helpers in entity-distance-pair-card.js.
import { test } from "node:test";
import assert from "node:assert/strict";
import { captureCard } from "./_harness.mjs";

const { classes, helpers } = await captureCard("entity-distance-pair-card.js", [
  "_formatDistance",
  "_formatMinutes",
  "_formatTs",
  "_slug",
  "_getPairs",
  "_pairEntities",
  "_pairLabel",
  "_val",
  "_num",
  "_zoneColor",
  "_dirIcon",
  "_dirColor",
]);
const {
  _formatDistance,
  _formatMinutes,
  _formatTs,
  _slug,
  _getPairs,
  _pairEntities,
  _pairLabel,
  _val,
  _num,
  _zoneColor,
  _dirIcon,
  _dirColor,
} = helpers;

test("card classes registered", () => {
  assert.ok(classes["entity-distance-pair-card"]);
  assert.ok(classes["entity-distance-pair-card-editor"]);
});

test("_formatDistance: threshold + null", () => {
  assert.equal(_formatDistance(999), "999 m");
  assert.equal(_formatDistance(1000), "1.0 km");
  assert.equal(_formatDistance(2500), "2.5 km");
  assert.equal(_formatDistance(null), "—");
});

test("_formatMinutes: boundaries and week carry", () => {
  assert.equal(_formatMinutes(0), "0 min");
  assert.equal(_formatMinutes(0.5), "< 1 min");
  assert.equal(_formatMinutes(59), "59 min");
  // Sub-minute values round both ways (not floor/ceil): 30.4 -> 30, 30.6 -> 31.
  assert.equal(_formatMinutes(30.4), "30 min");
  assert.equal(_formatMinutes(30.6), "31 min");
  assert.equal(_formatMinutes(60), "1h");
  assert.equal(_formatMinutes(90), "1h 30m");
  assert.equal(_formatMinutes(29822.78), "2w 6d");
  assert.equal(_formatMinutes(null), "—");
});

test("_formatTs: rounds, junk -> em dash", () => {
  const ago = (sec) => new Date(Date.now() - sec * 1000).toISOString();
  assert.equal(_formatTs(ago(59)), "just now");
  assert.equal(_formatTs(ago(60)), "1m ago"); // 60 s boundary
  assert.equal(_formatTs(ago(90)), "2m ago"); // 1.5 min ROUNDS to 2 (not floor -> 1)
  assert.equal(_formatTs(ago(6900)), "2h ago");
  assert.equal(_formatTs("unavailable"), "—");
});

test("_slug: prefix/suffix guard", () => {
  assert.equal(_slug("sensor.a_b_settings"), "a_b");
  assert.equal(_slug("sensor.a_b_distance"), null);
  assert.equal(_slug("sensor.a_b"), null);
  assert.equal(_slug("light.x"), null);
});

// Pair discovery goes through the per-pair Settings sensor (K51): it keeps
// entity_a/entity_b when the pair's distance sensor is unavailable.
const settings = (slug, a, b) => ({
  [`sensor.${slug}_settings`]: {
    entity_id: `sensor.${slug}_settings`,
    state: "proximity ≤ 200m",
    attributes: a ? { entity_a: a, entity_b: b } : {},
  },
});
const unavailableDistance = (slug) => ({
  [`sensor.${slug}_distance`]: {
    entity_id: `sensor.${slug}_distance`,
    state: "unavailable",
    attributes: { friendly_name: "Alice & Bob Distance" }, // no entity_a/entity_b
  },
});

test("_getPairs: discovered via Settings sensor even when distance is unavailable", () => {
  const states = {
    ...settings("alice_bob", "person.alice", "person.bob"),
    ...unavailableDistance("alice_bob"),
    ...settings("entity_distance_alice_bob_carol"), // group-level settings: no entity_a
  };
  assert.deepEqual(_getPairs({ states }).map((p) => p.slug), ["alice_bob"]);
});

test("_pairEntities: reads entity ids from the Settings sensor", () => {
  const states = settings("alice_bob", "person.alice", "person.bob");
  const found = _pairEntities({ states }, "alice_bob");
  assert.equal(found.entityA, "person.alice");
  assert.equal(found.entityB, "person.bob");
  const missing = _pairEntities({ states }, "missing");
  assert.equal(missing.entityA, undefined);
  assert.equal(missing.entityB, undefined);
});

test("_pairLabel: strips the integration prefix/suffix from the friendly name", () => {
  const dist = (friendly_name) => ({
    states: { "sensor.a_b_distance": { state: "5", attributes: { friendly_name } } },
  });
  assert.equal(_pairLabel(dist("Alice & Bob Distance"), "a_b"), "Alice & Bob");
  assert.equal(_pairLabel(dist("Entity Distance — Alice — Bob — Distance"), "a_b"), "Alice & Bob");
  // No distance sensor (or no friendly name): title-cased slug.
  assert.equal(_pairLabel({ states: {} }, "alice_bob"), "Alice Bob");
});

test("_val/_num: unknown, unavailable and missing sensors read as null; junk is not a number", () => {
  const sensor = (state) => ({ state, attributes: {} });
  const hass = {
    states: {
      "sensor.p_distance": sensor("12.5"),
      "sensor.p_direction": sensor("approaching"),
      "sensor.p_eta": sensor("unknown"),
      "sensor.p_speed": sensor("unavailable"),
    },
  };
  assert.equal(_val(hass, "p", "direction"), "approaching");
  assert.equal(_val(hass, "p", "eta"), null);
  assert.equal(_val(hass, "p", "speed"), null);
  assert.equal(_val(hass, "p", "missing"), null);
  assert.equal(_val(hass, "p", "missing", "x"), "x");
  assert.equal(_num(hass, "p", "distance"), 12.5);
  assert.equal(_num(hass, "p", "direction"), null); // non-numeric state
  assert.equal(_num(hass, "p", "eta"), null);
});

test("_zoneColor: all buckets + null fallback", () => {
  assert.equal(_zoneColor("very_near"), "#4caf50");
  assert.equal(_zoneColor("near"), "#8bc34a");
  assert.equal(_zoneColor("mid"), "#ff9800");
  assert.equal(_zoneColor("far"), "#ff5722");
  assert.equal(_zoneColor("very_far"), "#9e9e9e");
  assert.equal(_zoneColor("bogus"), null);
});

test("_dirIcon/_dirColor", () => {
  assert.equal(_dirIcon("approaching"), "↓");
  assert.equal(_dirIcon("stationary"), "•");
  assert.equal(_dirIcon("x"), "?");
  assert.match(_dirColor("approaching"), /edc-approach/);
});

// ── diagnostics A/B column mapping (K53) ─────────────────────────────────────

function diagSplit(states, prefix, entities) {
  const Card = classes["entity-distance-pair-card"];
  const card = new Card();
  card.hass = {
    states: {
      "sensor.p_settings": { state: "x", attributes: entities },
      ...states,
    },
  };
  return card._diagSplit("p", prefix, "m", false);
}

const acc = (id, owner, value) => ({
  [`sensor.p_${id}`]: {
    state: value,
    attributes: { friendly_name: `Alice & Bob GPS Accuracy (${owner})` },
  },
});

test("_diagSplit: names with accents/punctuation map to the right column (K53)", () => {
  const entities = { entity_a: "person.zoe", entity_b: "person.jean_luc" };
  const names = {
    "person.zoe": { state: "home", attributes: { friendly_name: "Zoë" } },
    "person.jean_luc": { state: "home", attributes: { friendly_name: "Jean-Luc" } },
  };
  // Registered in B-then-A order: creation-order fallback would swap the columns.
  const states = {
    ...names,
    ...acc("gps_accuracy_jean_luc", "Jean-Luc", "20"),
    ...acc("gps_accuracy_zoe", "Zoë", "5"),
  };
  const out = diagSplit(states, "gps_accuracy_", entities);
  assert.equal(out.a.val, "5.0 m"); // Zoë = entity_a
  assert.equal(out.b.val, "20.0 m"); // Jean-Luc = entity_b
});

test("_diagSplit: falls back to creation order when names do not match", () => {
  const entities = { entity_a: "person.a", entity_b: "person.b" };
  const states = {
    ...acc("gps_accuracy_x", "Renamed X", "1"),
    ...acc("gps_accuracy_y", "Renamed Y", "2"),
  };
  const out = diagSplit(states, "gps_accuracy_", entities);
  assert.equal(out.a.val, "1.0 m");
  assert.equal(out.b.val, "2.0 m");
});

test("_diagSplit: single sensor, no pair entities", () => {
  const out = diagSplit(acc("gps_accuracy_x", "X", "3"), "gps_accuracy_", {});
  assert.equal(out.a.val, "3.0 m");
  assert.equal(out.b, null);
  assert.equal(diagSplit({}, "gps_accuracy_", {}).a, null);
});

// ── editor shows the real default for absent keys (K54) ──────────────────────

test("pair editor: absent default-on key renders checked, default-off unchecked", () => {
  const Editor = classes["entity-distance-pair-card-editor"];
  const ed = new Editor();
  ed.setConfig({ slug: "a_b" }); // minimal YAML: no show_* keys
  assert.match(ed._checkRow("show_entity_states", "L").__html, /\.checked=true/);
  assert.match(ed._checkRow("show_altitude", "L").__html, /\.checked=false/);
  ed.setConfig({ slug: "a_b", show_entity_states: false, show_altitude: true });
  assert.match(ed._checkRow("show_entity_states", "L").__html, /\.checked=false/);
  assert.match(ed._checkRow("show_altitude", "L").__html, /\.checked=true/);
});

// ── no-signal badge ──────────────────────────────────────────────────────────

function renderPair(proxState) {
  const Card = classes["entity-distance-pair-card"];
  const card = new Card();
  card.setConfig({ slug: "alice_bob", show_last_seen: true });
  card.hass = {
    states: {
      "binary_sensor.alice_bob_in_proximity": { state: proxState, attributes: {} },
      "sensor.alice_bob_distance": {
        state: "1500",
        attributes: { friendly_name: "Alice & Bob Distance" },
      },
    },
  };
  return card.render().__html;
}

test("pair badge: on -> In Proximity, off -> Not in Proximity", () => {
  assert.match(renderPair("on"), /prox-badge on">\s*In Proximity/);
  assert.match(renderPair("off"), /prox-badge off">\s*Not in Proximity/);
});

test("pair badge: unavailable/unknown -> neutral No signal, no Together now", () => {
  for (const st of ["unavailable", "unknown"]) {
    const out = renderPair(st);
    assert.match(out, /prox-badge nosignal">\s*No signal/);
    assert.doesNotMatch(out, /Not in Proximity|In Proximity|Together now/);
  }
  assert.match(renderPair("on"), /Together now/);
});

// ── unit-aware readings, state label, empty blocks (batch j) ─────────────────

function renderPairWith(states, config = {}) {
  const Card = classes["entity-distance-pair-card"];
  const card = new Card();
  card.setConfig({ slug: "alice_bob", ...config });
  card.hass = {
    states: {
      "binary_sensor.alice_bob_in_proximity": { state: "off", attributes: {} },
      "sensor.alice_bob_settings": {
        state: "x",
        attributes: { entity_a: "person.alice", entity_b: "person.bob" },
      },
      ...states,
    },
  };
  return card.render().__html;
}

const withUnit = (state, unit) => ({ state, attributes: { unit_of_measurement: unit } });

test("pair: distance/speed/accuracy honour the sensor's display unit (US customary)", () => {
  const out = renderPairWith({
    "sensor.alice_bob_distance": withUnit("3281", "ft"), // 1000 m
    "sensor.alice_bob_approach_speed": withUnit("6.2", "mph"), // ~10 km/h
    "sensor.alice_bob_direction": { state: "approaching", attributes: {} },
  });
  assert.match(out, /distance-value[^>]*>1\.0 km</);
  assert.match(out, /10\.0 km\/h/);
  // GPS accuracy diagnostic is labelled with the sensor's real unit, not "m".
  const split = diagSplit(
    { "sensor.p_gps_accuracy_x": { state: "32.8", attributes: { unit_of_measurement: "ft" } } },
    "gps_accuracy_",
    {}
  );
  assert.equal(split.a.val, "32.8 ft");
});

test("pair: missing/unknown unit attribute falls back to the raw number", () => {
  const out = renderPairWith({
    "sensor.alice_bob_distance": { state: "1500", attributes: {} },
    "sensor.alice_bob_approach_speed": withUnit("5", "furlongs/fortnight"),
  });
  assert.match(out, /distance-value[^>]*>1\.5 km</);
  assert.match(out, /5\.0 km\/h/);
});

test("pair: zone friendly name is shown verbatim, not title-cased", () => {
  const out = renderPairWith({
    "person.alice": { state: "Joe's Gym", attributes: { friendly_name: "Alice" } },
    "person.bob": { state: "my_place", attributes: { friendly_name: "Bob" } },
  });
  assert.match(out, /entity-state-value">Joe's Gym</);
  assert.match(out, /entity-state-value">my_place</);
  assert.doesNotMatch(out, /Joe'S/);
});

test("pair: no empty stat-boxes/divider when every time-stat value is unavailable", () => {
  const out = renderPairWith({
    "sensor.alice_bob_distance": { state: "10", attributes: {} },
    "sensor.alice_bob_today_proximity_time": { state: "unavailable", attributes: {} },
  });
  assert.doesNotMatch(out, /stat-boxes/);
  const withValue = renderPairWith({
    "sensor.alice_bob_distance": { state: "10", attributes: {} },
    "sensor.alice_bob_today_proximity_time": { state: "30", attributes: {} },
  });
  assert.match(withValue, /Together today/);
});

test("pair: proximity-duration 'since' shows a date only", () => {
  const out = renderPairWith(
    {
      "sensor.alice_bob_distance": { state: "10", attributes: {} },
      "sensor.alice_bob_proximity_duration": { state: "30", attributes: {} },
      "sensor.alice_bob_proximity_tracking_started": {
        state: "2026-03-05T14:37:00+00:00",
        attributes: {},
      },
    },
    { show_proximity_duration: true }
  );
  assert.match(out, /since [^<]*2026</);
  assert.doesNotMatch(out, /since [^<]*\d:\d\d/); // no time-of-day
});

test("pair: getStubConfig yields a config setConfig accepts, even with no pairs", () => {
  const Card = classes["entity-distance-pair-card"];
  const stub = Card.getStubConfig({ states: {} });
  assert.doesNotThrow(() => new Card().setConfig(stub));
});

test("pair: duration sensors honour the sensor's display unit (s/ms/h/d)", () => {
  const out = renderPairWith({
    "sensor.alice_bob_distance": withUnit("10", "m"),
    "sensor.alice_bob_direction": { state: "approaching", attributes: {} },
    "sensor.alice_bob_approach_speed": withUnit("5", "km/h"),
    "sensor.alice_bob_estimated_arrival_time": withUnit("0.5", "h"), // 30 min
    "sensor.alice_bob_proximity_duration": withUnit("7200", "s"), // 2 h
    "sensor.alice_bob_today_proximity_time": withUnit("1", "d"), // 1 d
    "sensor.alice_bob_today_unaccounted_time": withUnit("120000", "ms"), // 2 min
    "sensor.alice_bob_today_very_near_time": withUnit("5400", "s"), // 1h 30m
  }, { show_proximity_duration: true, show_unaccounted_time: true, show_today_zone_times: true });
  assert.match(out, /#9333ea">30 min</);
  assert.match(out, /#6366f1">2h</);
  assert.match(out, /#16a34a">1d</);
  assert.match(out, /#d97706">2 min</);
  assert.match(out, /zone-chip-value[^>]*>1h 30m</);
});

test("pair: duration sensor without/with unknown unit stays raw minutes", () => {
  const out = renderPairWith({
    "sensor.alice_bob_distance": withUnit("10", "m"),
    "sensor.alice_bob_direction": { state: "approaching", attributes: {} },
    "sensor.alice_bob_approach_speed": withUnit("5", "km/h"),
    "sensor.alice_bob_estimated_arrival_time": { state: "30", attributes: {} },
    "sensor.alice_bob_proximity_duration": withUnit("120", "fortnights"),
  }, { show_proximity_duration: true });
  assert.match(out, /#9333ea">30 min</);
  assert.match(out, /#6366f1">2h</);
});

test("pair: distance/speed tables cover every unit HA offers", () => {
  const dist = (state, unit) =>
    renderPairWith({ "sensor.alice_bob_distance": withUnit(state, unit) }).match(/distance-value[^>]*>([^<]*)</)[1];
  assert.equal(dist("1500", "mm"), "2 m");
  assert.equal(dist("1", "nmi"), "1.9 km");
  const speed = (state, unit) =>
    renderPairWith({
      "sensor.alice_bob_direction": { state: "approaching", attributes: {} },
      "sensor.alice_bob_approach_speed": withUnit(state, unit),
    }).match(/([\d.]+) km\/h/)[1];
  assert.equal(speed("10", "ft/s"), "11.0");
  assert.equal(speed("10", "in/s"), "0.9");
  assert.equal(speed("10000", "mm/s"), "36.0");
  assert.equal(speed("1000000", "in/h"), "25.4");
  assert.equal(speed("10000000", "mm/h"), "10.0");
  assert.equal(speed("240000000", "mm/d"), "10.0");
  assert.equal(speed("9448818", "in/d"), "10.0");
});
