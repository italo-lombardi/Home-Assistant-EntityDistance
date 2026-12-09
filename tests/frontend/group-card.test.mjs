// Unit tests for the pure helpers in entity-distance-group-card.js.
import { test } from "node:test";
import assert from "node:assert/strict";
import { captureCard } from "./_harness.mjs";

const { classes, helpers } = await captureCard("entity-distance-group-card.js", [
  "_formatDistance",
  "_nameHue",
  "_initials",
  "_zoneColor",
  "_dirArrow",
  "_encodeAttr",
]);
const {
  _formatDistance,
  _nameHue,
  _initials,
  _zoneColor,
  _dirArrow,
  _encodeAttr,
} = helpers;

test("card classes registered", () => {
  assert.ok(classes["entity-distance-group-card"]);
  assert.ok(classes["entity-distance-group-card-editor"]);
});

test("_formatDistance: threshold + null", () => {
  assert.equal(_formatDistance(999), "999 m");
  assert.equal(_formatDistance(1000), "1.0 km");
  assert.equal(_formatDistance(null), "—");
});

test("_nameHue: deterministic, in range", () => {
  const h = _nameHue("Kitchen");
  assert.equal(h, _nameHue("Kitchen"));
  assert.ok(h >= 0 && h < 360);
});

test("_initials: 1-2 upper-cased letters", () => {
  assert.equal(_initials("Alice Smith"), "AS");
  assert.equal(_initials("bob"), "BO");
  assert.equal(_initials(""), "?");
});

test("_zoneColor: map lookup with grey fallback", () => {
  assert.equal(_zoneColor("very_near"), "#4caf50");
  assert.equal(_zoneColor("near"), "#8bc34a");
  assert.equal(_zoneColor("mid"), "#ff9800");
  assert.equal(_zoneColor("far"), "#ff5722");
  assert.equal(_zoneColor("very_far"), "#9e9e9e");
  assert.equal(_zoneColor("unknown_bucket"), "#9e9e9e"); // grey fallback, not null here
});

test("_dirArrow: map lookup with empty fallback", () => {
  assert.equal(_dirArrow("approaching"), "↓");
  assert.equal(_dirArrow("diverging"), "↑");
  assert.equal(_dirArrow("stationary"), "•");
  assert.equal(_dirArrow("other"), "");
});

test("_encodeAttr: escapes HTML-significant chars (XSS guard)", () => {
  assert.equal(_encodeAttr(`a&b"c<d>e`), "a&amp;b&quot;c&lt;d&gt;e");
  assert.equal(_encodeAttr('"><script>'), "&quot;&gt;&lt;script&gt;");
  assert.equal(_encodeAttr(42), "42"); // coerces non-strings
});

// ── pair discovery (K51/K52/K79) ─────────────────────────────────────────────

const g = await captureCard("entity-distance-group-card.js", [
  "_getPairsForEntities",
  "_discoverGroups",
  "_validState",
]);
const { _getPairsForEntities, _discoverGroups, _validState } = g.helpers;

const pairStates = (pairs) => {
  const states = {};
  for (const [slug, a, b] of pairs) {
    states[`sensor.${slug}_settings`] = {
      entity_id: `sensor.${slug}_settings`,
      state: "x",
      attributes: { entity_a: a, entity_b: b },
    };
    // distance sensor unavailable: no entity_a/entity_b attributes
    states[`sensor.${slug}_distance`] = {
      entity_id: `sensor.${slug}_distance`,
      state: "unavailable",
      attributes: {},
    };
  }
  states["sensor.entity_distance_x_settings"] = {
    entity_id: "sensor.entity_distance_x_settings",
    state: "x",
    attributes: {}, // group-level settings sensor
  };
  return states;
};

test("_getPairsForEntities: found via Settings sensor while distance is unavailable", () => {
  const hass = { states: pairStates([["a_b", "person.a", "person.b"]]) };
  const pairs = _getPairsForEntities(hass, ["person.a", "person.b"]);
  assert.equal(pairs.length, 1);
  assert.equal(pairs[0].slug, "a_b");
  assert.equal(pairs[0].entityA, "person.a");
  assert.equal(pairs[0].entityB, "person.b");
  // Clicking a line opens the distance sensor, not the settings sensor.
  assert.equal(pairs[0].distEntityId, "sensor.a_b_distance");
});

test("_getPairsForEntities: ignores pairs with entities outside the list", () => {
  const hass = { states: pairStates([["a_c", "person.a", "person.c"]]) };
  assert.equal(_getPairsForEntities(hass, ["person.a", "person.b"]).length, 0);
});

test("_discoverGroups: finds the maximal group, skips group-level settings", () => {
  const hass = {
    states: pairStates([
      ["a_b", "person.a", "person.b"],
      ["a_c", "person.a", "person.c"],
      ["b_c", "person.b", "person.c"],
    ]),
  };
  const groups = _discoverGroups(hass);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].entities.join(","), "person.a,person.b,person.c");
});

test("_discoverGroups: hub entity with many partners stays bounded (K79)", () => {
  const pairs = [];
  for (let i = 0; i < 40; i++) pairs.push([`hub_${i}`, "person.hub", `person.p${i}`]);
  const t0 = Date.now();
  const groups = _discoverGroups({ states: pairStates(pairs) });
  assert.equal(groups.length, 40); // star graph: only the 40 edges are cliques
  assert.ok(Date.now() - t0 < 2000);
});

test("_discoverGroups: clique size is capped at 5", () => {
  const ids = ["a", "b", "c", "d", "e", "f"].map((x) => `person.${x}`);
  const pairs = [];
  for (let i = 0; i < ids.length; i++)
    for (let j = i + 1; j < ids.length; j++) pairs.push([`p${i}_${j}`, ids[i], ids[j]]);
  const groups = _discoverGroups({ states: pairStates(pairs) });
  assert.ok(groups.length > 0);
  assert.ok(groups.every((grp) => grp.entities.length <= 5));
});

test("_validState: unknown/unavailable/missing -> undefined (K57)", () => {
  assert.equal(_validState({ state: "very_near" }), "very_near");
  assert.equal(_validState({ state: "unknown" }), undefined);
  assert.equal(_validState({ state: "unavailable" }), undefined);
  assert.equal(_validState(undefined), undefined);
});

// ── shouldUpdate (K52) ───────────────────────────────────────────────────────

function makeCard(config, pairs, hass) {
  const Card = g.classes["entity-distance-group-card"];
  const c = new Card();
  c._config = config;
  c._pairs = pairs;
  c.hass = hass;
  return c;
}

test("shouldUpdate: rebuilds when a missing pair appears (startup race)", () => {
  const cfg = { entities: ["person.a", "person.b"] };
  const old = { states: {} };
  // Last rebuild found no pairs; the settings sensor has now been registered.
  const hass = { states: pairStates([["a_b", "person.a", "person.b"]]) };
  const card = makeCard(cfg, [], hass);
  assert.equal(card.shouldUpdate(new Map([["hass", old]])), true);
});

test("shouldUpdate: incomplete graph but nothing new discovered -> no rerender", () => {
  const cfg = { entities: ["person.a", "person.b"] };
  const hass = { states: {} };
  const card = makeCard(cfg, [], hass);
  assert.equal(card.shouldUpdate(new Map([["hass", { states: {} }]])), false);
});

test("shouldUpdate: complete graph only reacts to watched ids", () => {
  const cfg = { entities: ["person.a", "person.b"] };
  const states = pairStates([["a_b", "person.a", "person.b"]]);
  const pair = { slug: "a_b", entityA: "person.a", entityB: "person.b" };
  const card = makeCard(cfg, [pair], { states });
  // unrelated entity changed
  const old = { states: { ...states } };
  card.hass = { states: { ...states, "light.x": { state: "on" } } };
  assert.equal(card.shouldUpdate(new Map([["hass", old]])), false);
  // watched distance sensor changed
  card.hass = {
    states: { ...states, "sensor.a_b_distance": { ...states["sensor.a_b_distance"], state: "5" } },
  };
  assert.equal(card.shouldUpdate(new Map([["hass", old]])), true);
});

test("shouldUpdate: hidden entities are not expected to have pairs", () => {
  const cfg = { entities: ["person.a", "person.b", "person.c"], hidden_entities: ["person.c"] };
  const states = pairStates([["a_b", "person.a", "person.b"]]);
  const pair = { slug: "a_b", entityA: "person.a", entityB: "person.b" };
  const card = makeCard(cfg, [pair], { states });
  // 2 visible entities -> 1 expected pair, which exists: no discovery scan, no rerender.
  assert.equal(card.shouldUpdate(new Map([["hass", { states }]])), false);
});

// ── batch j: unit-aware distance, NaN guard, No signal, stale SVG, zone label ─

function fakeWrap() {
  return {
    innerHTML: "OLD",
    style: { height: "300px" },
    getBoundingClientRect: () => ({ width: 360 }),
    querySelectorAll: () => [],
  };
}

function groupCard(config, states) {
  const c = new g.classes["entity-distance-group-card"]();
  c.setConfig({ entities: ["person.a", "person.b"], ...config });
  c.hass = { states: Object.fromEntries(Object.entries(states).filter(([, s]) => s).map(([id, s]) => [id, { entity_id: id, ...s }])) };
  const wrap = fakeWrap();
  c.shadowRoot = { querySelector: () => wrap };
  return { c, wrap };
}

const groupStates = (prox, dist) => ({
  ...pairStates([["a_b", "person.a", "person.b"]]),
  "sensor.a_b_distance": undefined,
  "person.a": { state: "Joe's Gym", attributes: { friendly_name: "A" } },
  "person.b": { state: "not_home", attributes: { friendly_name: "B" } },
  "binary_sensor.a_b_in_proximity": { state: prox, attributes: {} },
  ...(dist ? { "sensor.a_b_distance": dist } : {}),
});

test("group: edge distance honours the sensor's display unit", () => {
  const { c, wrap } = groupCard({}, groupStates("off", { state: "3281", attributes: { unit_of_measurement: "ft" } }));
  c._buildSim(360);
  c._renderSVG();
  assert.match(wrap.innerHTML, />1\.0 km</);
});

test("group: non-fixed layout scales edges by distance in metres, whatever the display unit", () => {
  const states = {
    ...pairStates([["a_b", "person.a", "person.b"], ["a_c", "person.a", "person.c"], ["b_c", "person.b", "person.c"]]),
    "sensor.a_b_distance": { state: "3281", attributes: { unit_of_measurement: "ft" } }, // ~1000 m
    "sensor.a_c_distance": { state: "6562", attributes: { unit_of_measurement: "ft" } }, // ~2000 m
    "sensor.b_c_distance": { state: "6562", attributes: { unit_of_measurement: "ft" } },
  };
  const { c } = groupCard({ entities: ["person.a", "person.b", "person.c"], fixed_layout: false }, states);
  c._buildSim(360);
  const [ab, ac] = c._sim.edges;
  assert.ok(ab.targetLength < ac.targetLength, `${ab.targetLength} should be shorter than ${ac.targetLength}`);
});

test("group: missing distance entity gives no NaN label", () => {
  const { c, wrap } = groupCard({}, groupStates("off", undefined));
  c._buildSim(360);
  c._renderSVG();
  assert.doesNotMatch(wrap.innerHTML, /NaN/);
});

test("group: hiding down to <2 visible nodes clears the stale SVG and height", () => {
  const { c, wrap } = groupCard({}, groupStates("off", { state: "10", attributes: {} }));
  c._buildSim(360);
  c._config = { ...c._config, hidden_entities: ["person.b"] };
  c._buildSim(360);
  c._renderSVG();
  assert.equal(wrap.innerHTML, "");
  assert.equal(wrap.style.height, "0");
});

test("group: node state label is the raw zone name", () => {
  const { c, wrap } = groupCard({}, groupStates("off", { state: "10", attributes: {} }));
  c._buildSim(360);
  c._renderSVG();
  assert.match(wrap.innerHTML, />Joe's Gym</);
});

test("group badge: all pairs unavailable/unknown -> No signal, not '0 of N'", () => {
  for (const st of ["unavailable", "unknown"]) {
    const out = groupCard({}, groupStates(st)).c.render().__html;
    assert.match(out, /No signal/);
    assert.doesNotMatch(out, /in proximity/);
  }
  assert.match(groupCard({}, groupStates("off")).c.render().__html, /0 of 1 pair in proximity/);
  assert.match(groupCard({}, groupStates("on")).c.render().__html, /1 of 1 pair in proximity/);
});

test("group: getStubConfig yields a config setConfig accepts, even with no pairs", () => {
  const Card = g.classes["entity-distance-group-card"];
  assert.doesNotThrow(() => new Card().setConfig(Card.getStubConfig({ states: {} })));
});

test("group: edge distance table covers mm and nmi", () => {
  for (const [state, unit, text] of [["1500", "mm", />2 m</], ["1", "nmi", />1\.9 km</]]) {
    const { c, wrap } = groupCard({}, groupStates("off", { state, attributes: { unit_of_measurement: unit } }));
    c._buildSim(360);
    c._renderSVG();
    assert.match(wrap.innerHTML, text);
  }
});
