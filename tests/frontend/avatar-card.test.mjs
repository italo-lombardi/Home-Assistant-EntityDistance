// Unit tests for the pure helpers in entity-distance-avatar-card.js.
// Run with: node --test "tests/frontend/*.test.mjs"
import { test } from "node:test";
import assert from "node:assert/strict";
import { captureCard } from "./_harness.mjs";

const { classes, helpers } = await captureCard("entity-distance-avatar-card.js", [
  "_formatDistance",
  "_formatMinutes",
  "_formatTs",
  "_formatDate",
  "_slug",
  "_getPairs",
  "_pairEntities",
  "_initials",
  "_nameHue",
  "_zoneColor",
  "_dirIcon",
  "_dirColor",
]);
const {
  _formatDistance,
  _formatMinutes,
  _formatTs,
  _formatDate,
  _slug,
  _getPairs,
  _pairEntities,
  _initials,
  _nameHue,
  _zoneColor,
  _dirIcon,
  _dirColor,
} = helpers;

test("card classes registered", () => {
  assert.ok(classes["entity-distance-avatar-card"], "card class captured");
  assert.ok(classes["entity-distance-avatar-card-editor"], "editor class captured");
});

test("_formatDistance: metres below 1 km, rounded", () => {
  assert.equal(_formatDistance(0), "0 m");
  assert.equal(_formatDistance(4.4), "4 m");
  assert.equal(_formatDistance(4.6), "5 m");
  assert.equal(_formatDistance(999), "999 m");
});

test("_formatDistance: km at/above the 1000 m threshold, 1 d.p.", () => {
  assert.equal(_formatDistance(1000), "1.0 km");
  assert.equal(_formatDistance(1500), "1.5 km");
  assert.equal(_formatDistance(12345), "12.3 km");
});

test("_formatDistance: null/undefined render as em dash", () => {
  assert.equal(_formatDistance(null), "—");
  assert.equal(_formatDistance(undefined), "—");
});

test("_formatMinutes: small-value branches", () => {
  assert.equal(_formatMinutes(null), "—");
  assert.equal(_formatMinutes(0), "0 min");
  assert.equal(_formatMinutes(0.5), "< 1 min");
  assert.equal(_formatMinutes(1), "1 min");
  assert.equal(_formatMinutes(59), "59 min");
  // Rounds both ways (not floor/ceil): 30.4 -> 30, 30.6 -> 31.
  assert.equal(_formatMinutes(30.4), "30 min");
  assert.equal(_formatMinutes(30.6), "31 min");
});

test("_formatMinutes: hours/days split at the 60-min boundary", () => {
  assert.equal(_formatMinutes(60), "1h");
  assert.equal(_formatMinutes(90), "1h 30m");
  assert.equal(_formatMinutes(1440), "1d");
  assert.equal(_formatMinutes(1500), "1d 1h");
});

test("_formatMinutes: weeks are exact, no re-rounding carry (regression)", () => {
  // 29822.78 min -> 2w 6d, never 2w 7d. Guards the float->seconds->split path.
  assert.equal(_formatMinutes(29822.78), "2w 6d");
  assert.equal(_formatMinutes(10080), "1w"); // exactly 7 days
  assert.equal(_formatMinutes(11520), "1w 1d"); // 8 days
});

test("_formatTs: relative time rounds (not floors) to match HA", () => {
  const ago = (sec) => new Date(Date.now() - sec * 1000).toISOString();
  assert.equal(_formatTs(ago(30)), "just now"); // < 60 s
  assert.equal(_formatTs(ago(59)), "just now"); // still under a minute
  assert.equal(_formatTs(ago(60)), "1m ago"); // 60 s boundary flips
  assert.equal(_formatTs(ago(90)), "2m ago"); // 1.5 min rounds to 2
  assert.equal(_formatTs(ago(6900)), "2h ago"); // 1h55m rounds to 2h
  assert.equal(_formatTs(ago(100000)), "1d ago");
});

test("_formatTs: junk input renders em dash", () => {
  assert.equal(_formatTs(null), "—");
  assert.equal(_formatTs("unknown"), "—");
  assert.equal(_formatTs("unavailable"), "—");
  assert.equal(_formatTs("not-a-date"), "—");
});

test("_formatDate: null for junk, non-null string for a valid date", () => {
  assert.equal(_formatDate(null), null);
  assert.equal(_formatDate("unknown"), null);
  assert.equal(_formatDate("unavailable"), null);
  assert.equal(_formatDate("not-a-date"), null);
  // Locale output varies by runtime; assert it produced a non-empty string
  // and included the year rather than pinning an exact format.
  const out = _formatDate("2026-03-15T12:00:00Z");
  assert.equal(typeof out, "string");
  assert.match(out, /2026/);
});

test("_slug: strips sensor. prefix and _settings suffix", () => {
  assert.equal(_slug("sensor.alice_bob_settings"), "alice_bob");
  assert.equal(_slug("sensor.x_settings"), "x");
});

test("_slug: rejects ids missing prefix or suffix", () => {
  assert.equal(_slug("light.kitchen"), null);
  assert.equal(_slug("sensor.alice_bob"), null);
  assert.equal(_slug("sensor.alice_bob_distance"), null);
  assert.equal(_slug("alice_bob_settings"), null);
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

test("_initials: 1-2 letters, upper-cased", () => {
  assert.equal(_initials("Alice Smith"), "AS");
  assert.equal(_initials("bob"), "BO");
  assert.equal(_initials("alice_bob"), "AB"); // underscore split
  assert.equal(_initials(""), "?");
  assert.equal(_initials(null), "?");
});

test("_nameHue: deterministic and in [0,360)", () => {
  const h = _nameHue("Alice");
  assert.equal(h, _nameHue("Alice"), "stable for same input");
  assert.ok(h >= 0 && h < 360);
  assert.notEqual(_nameHue("Alice"), _nameHue("Bob"));
});

test("_zoneColor: all buckets, null fallback", () => {
  assert.equal(_zoneColor("very_near"), "#4caf50");
  assert.equal(_zoneColor("near"), "#8bc34a");
  assert.equal(_zoneColor("mid"), "#ff9800");
  assert.equal(_zoneColor("far"), "#ff5722");
  assert.equal(_zoneColor("very_far"), "#9e9e9e");
  assert.equal(_zoneColor("nope"), null);
});

test("_dirIcon/_dirColor: direction glyphs and colours", () => {
  assert.equal(_dirIcon("approaching"), "↓");
  assert.equal(_dirIcon("diverging"), "↑");
  assert.equal(_dirIcon("stationary"), "•");
  assert.equal(_dirIcon("weird"), "?");
  assert.match(_dirColor("approaching"), /edpc-approach/);
  assert.match(_dirColor("diverging"), /edpc-diverge/);
  assert.match(_dirColor("stationary"), /secondary-text-color/);
});

// ── render (K59, K60) ────────────────────────────────────────────────────────

function renderAvatar(config, states) {
  const Card = classes["entity-distance-avatar-card"];
  const card = new Card();
  card.setConfig({ slug: "alice_bob", ...config });
  card.hass = { states };
  return card.render().__html;
}

const baseStates = (direction, extraAttrs = {}) => ({
  "binary_sensor.alice_bob_in_proximity": { state: "off", attributes: {} },
  "sensor.alice_bob_distance": {
    state: "1500",
    attributes: { friendly_name: "Alice & Bob Distance" },
  },
  "sensor.alice_bob_settings": {
    state: "x",
    attributes: { entity_a: "person.alice", entity_b: "person.bob", ...extraAttrs },
  },
  "sensor.alice_bob_direction": { state: direction, attributes: {} },
  "sensor.alice_bob_approach_speed": { state: "5.0", attributes: {} },
  "person.alice": {
    state: "home",
    attributes: { friendly_name: "Alice", entity_picture: "/api/image/serve/alice" },
  },
  "person.bob": { state: "not_home", attributes: { friendly_name: "Bob" } },
});

test("avatar speed label follows direction (K59)", () => {
  assert.match(renderAvatar({}, baseStates("approaching")), /Approach speed/);
  assert.match(renderAvatar({}, baseStates("diverging")), /Diverging speed/);
  assert.doesNotMatch(renderAvatar({}, baseStates("diverging")), /Approach speed/);
});

test("avatar uses entity_a/entity_b from the pair when not configured (K60)", () => {
  const out = renderAvatar({}, baseStates("approaching"));
  assert.match(out, /<img src="\/api\/image\/serve\/alice"/); // picture of resolved person.alice
  assert.match(out, /person-name">Alice</); // real friendly name, not split from the title
  assert.match(out, /person-name">Bob</);
});

test("avatar: configured entity_a overrides the resolved one (K60)", () => {
  const states = {
    ...baseStates("approaching"),
    "person.zed": { state: "home", attributes: { friendly_name: "Zed" } },
  };
  assert.match(renderAvatar({ entity_a: "person.zed" }, states), /person-name">Zed</);
});

// ── editor shows the real default for absent keys (K54) ──────────────────────

test("avatar editor: absent default-on key renders checked, default-off unchecked", () => {
  const Editor = classes["entity-distance-avatar-card-editor"];
  const ed = new Editor();
  ed.setConfig({ slug: "a_b" }); // minimal YAML: no show_* keys
  assert.match(ed._checkRow("show_entity_states", "L").__html, /\.checked=true/);
  assert.match(ed._checkRow("show_altitude", "L").__html, /\.checked=false/);
  ed.setConfig({ slug: "a_b", show_entity_states: false, show_altitude: true });
  assert.match(ed._checkRow("show_entity_states", "L").__html, /\.checked=false/);
  assert.match(ed._checkRow("show_altitude", "L").__html, /\.checked=true/);
});

// ── no-signal badge ──────────────────────────────────────────────────────────

const avatarWith = (proxState, config = {}) =>
  renderAvatar({ show_last_seen: true, ...config }, {
    ...baseStates("approaching"),
    "binary_sensor.alice_bob_in_proximity": { state: proxState, attributes: {} },
  });

test("avatar badge: on -> In Proximity, off -> Not in Proximity", () => {
  assert.match(avatarWith("on"), /prox-badge on">\s*In Proximity/);
  assert.match(avatarWith("off"), /prox-badge off">\s*Not in Proximity/);
});

test("avatar badge: unavailable/unknown -> neutral No signal, no Together now", () => {
  for (const st of ["unavailable", "unknown"]) {
    const out = avatarWith(st);
    assert.match(out, /prox-badge nosignal">\s*No signal/);
    assert.doesNotMatch(out, /Not in Proximity|In Proximity|Together now/);
  }
  assert.match(avatarWith("on"), /Together now/);
});

// ── unit-aware readings, state label, initials sentinel, stub (batch j) ──────

test("avatar: distance and speed honour the sensor's display unit", () => {
  const states = baseStates("approaching");
  states["sensor.alice_bob_distance"] = {
    state: "3281",
    attributes: { friendly_name: "Alice & Bob Distance", unit_of_measurement: "ft" },
  };
  states["sensor.alice_bob_approach_speed"] = {
    state: "6.2",
    attributes: { unit_of_measurement: "mph" },
  };
  const out = renderAvatar({}, states);
  assert.match(out, /1\.0 km/);
  assert.match(out, /10\.0 km\/h/);
});

test("avatar: zone friendly name is shown verbatim", () => {
  const states = baseStates("approaching");
  states["person.bob"] = { state: "Joe's Gym", attributes: { friendly_name: "Bob" } };
  const out = renderAvatar({}, states);
  assert.match(out, /person-state">Joe's Gym</);
});

test("avatar: entity_a 'none' means initials; absent or '' keeps the pair's entity", () => {
  const withPhoto = renderAvatar({}, baseStates("approaching"));
  assert.match(withPhoto, /<img src="\/api\/image\/serve\/alice"/);
  // Older picker stubs persisted entity_a: "" -- must still resolve to the pair's entity.
  assert.match(renderAvatar({ entity_a: "" }, baseStates("approaching")), /<img src="\/api\/image\/serve\/alice"/);
  const out = renderAvatar({ entity_a: "none" }, baseStates("approaching"));
  assert.doesNotMatch(out, /<img src/);
  assert.match(out, /avatar-initials/);
  assert.match(out, /person-name">Bob</); // B unaffected
});

test("avatar editor: None writes 'none', Auto removes the key, changing pair clears overrides", () => {
  const Editor = classes["entity-distance-avatar-card-editor"];
  const ed = new Editor();
  ed.dispatchEvent = () => {};
  ed.setConfig({ slug: "a_b", entity_a: "person.x", entity_b: "person.y" });
  ed._select("entity_a", { target: { value: "none" } });
  assert.equal(ed._config.entity_a, "none");
  ed._select("entity_a", { target: { value: "" } });
  assert.equal("entity_a" in ed._config, false);
  ed._select("slug", { target: { value: "c_d" } });
  assert.equal(ed._config.slug, "c_d");
  assert.equal("entity_b" in ed._config, false);
});

test("avatar: getStubConfig yields a config setConfig accepts, even with no pairs", () => {
  const Card = classes["entity-distance-avatar-card"];
  assert.doesNotThrow(() => new Card().setConfig(Card.getStubConfig({ states: {} })));
});

test("avatar: duration sensors honour the sensor's display unit (s/ms/h/d)", () => {
  const states = baseStates("approaching");
  const u = (state, unit) => ({ state, attributes: { unit_of_measurement: unit } });
  states["sensor.alice_bob_estimated_arrival_time"] = u("0.5", "h"); // 30 min
  states["sensor.alice_bob_proximity_duration"] = u("7200", "s"); // 2 h
  states["sensor.alice_bob_today_proximity_time"] = u("1", "d"); // 1 d
  states["sensor.alice_bob_today_unaccounted_time"] = u("120000", "ms"); // 2 min
  const out = renderAvatar({ show_proximity_duration: true, show_unaccounted_time: true }, states);
  assert.match(out, /#9333ea">30 min</);
  assert.match(out, /#6366f1">2h</);
  assert.match(out, /#16a34a">1d</);
  assert.match(out, /#d97706">2 min</);
});

test("avatar: distance/speed tables cover every unit HA offers", () => {
  const dist = (state, unit) => {
    const s = baseStates("approaching");
    s["sensor.alice_bob_distance"] = { state, attributes: { unit_of_measurement: unit } };
    return renderAvatar({}, s);
  };
  assert.match(dist("1500", "mm"), /2 m\s*</);
  assert.match(dist("1", "nmi"), /1\.9 km\s*</);
  const speed = (state, unit) => {
    const s = baseStates("approaching");
    s["sensor.alice_bob_approach_speed"] = { state, attributes: { unit_of_measurement: unit } };
    return renderAvatar({}, s).match(/([\d.]+) km\/h/)[1];
  };
  assert.equal(speed("10", "ft/s"), "11.0");
  assert.equal(speed("10", "in/s"), "0.9");
  assert.equal(speed("10000", "mm/s"), "36.0");
  assert.equal(speed("1000000", "in/h"), "25.4");
  assert.equal(speed("10000000", "mm/h"), "10.0");
  assert.equal(speed("240000000", "mm/d"), "10.0");
  assert.equal(speed("9448818", "in/d"), "10.0");
});
