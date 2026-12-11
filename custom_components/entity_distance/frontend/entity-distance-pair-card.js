/**
 * Entity Distance Card
 * Lovelace custom card for the Entity Distance integration.
 */

const CARD_VERSION = "0.5.1";

console.info(
  `%c ENTITY-DISTANCE-PAIR-CARD %c v${CARD_VERSION} %c — github.com/italo-lombardi`,
  "color: white; background: #2196f3; font-weight: bold; padding: 2px 6px; border-radius: 3px 0 0 3px;",
  "color: #2196f3; background: #e3f2fd; font-weight: bold; padding: 2px 6px;",
  "color: #9e9e9e; background: #e3f2fd; padding: 2px 6px; border-radius: 0 3px 3px 0;"
);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "entity-distance-pair-card",
  name: "Entity Distance — Pair Card",
  description: "Shows distance, direction, proximity status, and time-together stats for a configured entity pair.",
  preview: true,
  documentationURL: "https://github.com/italo-lombardi/Home-Assistant-EntityDistance",
});

customElements.whenDefined("ha-panel-lovelace").then(() => {
  if (customElements.get("entity-distance-pair-card")) return;

  const haPanel = customElements.get("ha-panel-lovelace");
  if (!haPanel) return;
  const LitElement = Object.getPrototypeOf(haPanel);
  const { html, nothing } = LitElement.prototype;

  const css = LitElement.prototype.css || (() => {
    class CSSResult {
      constructor(t) { this.cssText = t; }
      toString() { return this.cssText; }
    }
    return (strings, ...values) => new CSSResult(
      strings.reduce((acc, s, i) => acc + s + (values[i] != null ? String(values[i]) : ""), "")
    );
  })();

  // ─── helpers ────────────────────────────────────────────────────────────────

  // Pair sensors are discovered through the per-pair Settings sensor: it carries
  // entity_a/entity_b and only goes unavailable when the coordinator fails. The
  // distance sensor drops its attributes once the pair is unavailable (signal lost
  // past the grace window), which used to make the pair vanish from the cards.
  // Group-level Settings sensors have no entity_a/entity_b and are skipped.
  // Slug = entity_id minus "sensor." prefix and "_settings" suffix.
  function _slug(id) {
    if (!id.startsWith("sensor.") || !id.endsWith("_settings")) return null;
    return id.slice("sensor.".length, -"_settings".length);
  }

  function _pairEntities(hass, slug) {
    const a = hass.states[`sensor.${slug}_settings`]?.attributes;
    return { entityA: a?.entity_a, entityB: a?.entity_b };
  }

  function _getPairs(hass) {
    return Object.keys(hass.states)
      .filter(id => {
        if (!id.startsWith("sensor.") || !id.endsWith("_settings")) return false;
        const s = hass.states[id];
        return s?.attributes?.entity_a != null;
      })
      .map(id => {
        const slug = _slug(id);
        const label = _pairLabel(hass, slug);
        return { slug, label };
      })
      .sort((a, b) => a.label.localeCompare(b.label));
  }

  function _pairLabel(hass, slug) {
    const distState = hass.states[`sensor.${slug}_distance`];
    if (distState?.attributes?.friendly_name) {
      return distState.attributes.friendly_name
        .replace(/^Entity Distance[^\w]*/i, "")
        .replace(/\s*[-—]?\s*Distance\s*$/i, "")
        .replace(" — ", " & ") || slug;
    }
    return slug.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
  }

  function _s(hass, slug, suffix) {
    return hass.states[`sensor.${slug}_${suffix}`] || null;
  }

  function _val(hass, slug, suffix, fallback = null) {
    const s = _s(hass, slug, suffix);
    if (!s || s.state === "unknown" || s.state === "unavailable") return fallback;
    return s.state;
  }

  // Distance/speed sensors carry a device_class, so HA may display them in ft/mi/mph.
  // Read them in the sensor's own unit and convert to metres / km/h before formatting.
  const _TO_M = { m: 1, km: 1000, cm: 0.01, mm: 0.001, in: 0.0254, ft: 0.3048, yd: 0.9144, mi: 1609.344, nmi: 1852 };
  const _TO_KMH = {
    "km/h": 1, "m/s": 3.6, mph: 1.609344, kn: 1.852, "ft/s": 1.09728, "in/s": 0.09144, "mm/s": 0.0036,
    "in/h": 0.0000254, "mm/h": 0.000001, "in/d": 0.0000254 / 24, "mm/d": 0.000001 / 24,
  };
  // Duration sensors (ETA, proximity/today times): HA lets the user pick s/ms/min/h/d; the cards work in minutes.
  const _TO_MIN = { min: 1, s: 1 / 60, ms: 1 / 60000, "μs": 1 / 60000000, h: 60, d: 1440, w: 10080 };

  // `toBase` (_TO_M / _TO_KMH / _TO_MIN) converts by the sensor's unit_of_measurement; unknown/absent unit = raw.
  function _num(hass, slug, suffix, toBase) {
    const v = _val(hass, slug, suffix);
    if (v === null) return null;
    const n = parseFloat(v);
    return isNaN(n) ? null : n * (toBase?.[_s(hass, slug, suffix).attributes?.unit_of_measurement] ?? 1);
  }

  function _formatDistance(m) {
    if (m === null || m === undefined) return "—";
    if (m >= 1000) return `${(m / 1000).toFixed(1)} km`;
    return `${Math.round(m)} m`;
  }

  function _formatMinutes(min) {
    if (min === null) return "—";
    if (min === 0) return "0 min";
    if (min < 1) return "< 1 min";
    if (min >= 60) {
      // Convert minutes to total seconds (1 d.p. of precision from sensor),
      // then split into w/d/h/m without re-rounding so the displayed parts
      // match the source value (e.g. 29822.78 min -> 2w 6d, never 2w 7d).
      // Weeks are exact (7d); nothing above (months/years need a calendar
      // the elapsed-seconds accumulator doesn't have). Show top two units.
      const totalSec = Math.round(min * 60);
      const w = Math.floor(totalSec / 604800);
      const d = Math.floor((totalSec % 604800) / 86400);
      const h = Math.floor((totalSec % 86400) / 3600);
      const m = Math.floor((totalSec % 3600) / 60);
      if (w > 0) return d > 0 ? `${w}w ${d}d` : `${w}w`;
      if (d > 0) return h > 0 ? `${d}d ${h}h` : `${d}d`;
      return m > 0 ? `${h}h ${m}m` : `${h}h`;
    }
    return `${Math.round(min)} min`;
  }

  function _formatDate(isoStr) {
    if (!isoStr || isoStr === "unknown" || isoStr === "unavailable") return null;
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return null;
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  }

  function _formatTs(isoStr) {
    if (!isoStr || isoStr === "unknown" || isoStr === "unavailable") return "—";
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return "—";
    const now = new Date();
    const diffMs = now - d;
    // Round (not floor) so a value 1h 55m ago shows "2h ago" -- matches HA's
    // built-in relative_time formatter, avoiding the "card 1h vs sensor 2h"
    // mismatch when the user views both side-by-side.
    const diffSec = Math.max(0, Math.round(diffMs / 1000));
    if (diffSec < 60) return "just now";
    const diffMin = Math.round(diffSec / 60);
    if (diffMin < 60) return `${diffMin}m ago`;
    const diffH = Math.round(diffSec / 3600);
    if (diffH < 24) return `${diffH}h ago`;
    const diffD = Math.round(diffSec / 86400);
    return `${diffD}d ago`;
  }

  function _zoneColor(bucket) {
    if (bucket === "very_near") return "#4caf50";
    if (bucket === "near") return "#8bc34a";
    if (bucket === "mid") return "#ff9800";
    if (bucket === "far") return "#ff5722";
    if (bucket === "very_far") return "#9e9e9e";
    return null;
  }

  function _entityStateLabel(hass, entityId) {
    if (!entityId) return null;
    const s = hass.states[entityId];
    if (!s || s.state === "unknown" || s.state === "unavailable") return null;
    // A tracker in a zone other than home reports the zone's friendly name as its state.
    if (s.state === "home") return "Home";
    if (s.state === "not_home") return "Away";
    return s.state;
  }

  function _dirIcon(dir) {
    if (dir === "approaching") return "↓";
    if (dir === "diverging") return "↑";
    if (dir === "stationary") return "•";
    return "?";
  }

  function _dirColor(dir) {
    if (dir === "approaching") return "var(--edc-approach, #4caf50)";
    if (dir === "diverging") return "var(--edc-diverge, #f44336)";
    return "var(--secondary-text-color)";
  }

  // ─── card defaults (also read by the editor so absent keys show their real value) ─

  const DEFAULTS = {
    show_distance: true,
    show_direction: true,
    show_zone: true,
    show_proximity_badge: true,
    show_speed: true,
    show_eta: true,
    show_altitude: false,
    show_proximity_duration: false,
    show_today_time: true,
    show_last_seen: false,
    show_today_zone_times: false,
    show_gps_accuracy: false,
    show_last_update: false,
    show_update_count: false,
    show_entity_states: true,
    show_proximity_rate: false,
    show_unaccounted_time: false,
    show_settings: false,
    compact: false,
  };

  // ─── card styles ─────────────────────────────────────────────────────────────

  const cardStyles = css`
    :host {
      --edc-approach: #4caf50;
      --edc-diverge: #f44336;
      --edc-proximity-on: #4caf50;
      --edc-proximity-off: #9e9e9e;
      --edc-divider: var(--divider-color, rgba(0,0,0,0.12));
      user-select: text;
    }

    ha-card { overflow: hidden; }

    .card-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 16px 16px 12px;
      gap: 8px;
    }
    .compact .card-header { padding: 12px 16px 8px; }

    .pair-title {
      display: flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
      overflow: hidden;
    }

    .pair-title-icon {
      font-size: 1.2rem;
      flex-shrink: 0;
    }

    .pair-title-text {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-size: 16px;
      color: var(--primary-text-color);
    }

    .pair-title-text strong {
      font-weight: 700;
    }

    .pair-title-text .pair-suffix {
      font-weight: 400;
      color: var(--secondary-text-color);
    }

    .prox-badge {
      font-size: 0.72rem;
      font-weight: 600;
      padding: 3px 10px;
      border-radius: 12px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .prox-badge.on {
      background: #4caf5022;
      color: var(--edc-proximity-on);
      border: 1px solid #4caf5055;
    }
    .prox-badge.off {
      background: #9e9e9e18;
      color: var(--edc-proximity-off);
      border: 1px solid #9e9e9e44;
    }
    .prox-badge.nosignal {
      background: #9e9e9e18;
      color: var(--secondary-text-color);
      border: 1px solid #9e9e9e44;
    }

    .divider { height: 1px; background: var(--edc-divider); margin: 0 16px; }

    /* ── hero row ── */
    .hero {
      display: flex;
      align-items: center;
      padding: 14px 16px 10px;
      gap: 16px;
    }
    .compact .hero { padding: 10px 16px 8px; }

    .distance-block { flex: 1; min-width: 0; }

    .distance-value {
      font-size: 2.6rem;
      font-weight: 700;
      color: var(--primary-text-color);
      line-height: 1;
      white-space: nowrap;
    }
    .compact .distance-value { font-size: 2rem; }

    .zone-label {
      font-size: 0.75rem;
      color: var(--secondary-text-color);
      margin-top: 4px;
      text-transform: capitalize;
    }

    /* ── entity state badges ── */
    .entity-states {
      display: flex;
      gap: 8px;
      padding: 10px 16px 10px;
      flex-wrap: wrap;
    }

    .entity-state-badge {
      display: flex;
      align-items: center;
      gap: 5px;
      background: var(--secondary-background-color, rgba(0,0,0,0.04));
      border: 1px solid var(--divider-color, rgba(0,0,0,0.1));
      border-radius: 12px;
      padding: 3px 10px 3px 8px;
      font-size: 0.78rem;
    }

    .entity-state-name {
      font-weight: 600;
      color: var(--primary-text-color);
    }

    .entity-state-sep {
      color: var(--secondary-text-color);
      font-size: 0.7rem;
    }

    .entity-state-value {
      color: var(--secondary-text-color);
    }

    .direction-block {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 2px;
      min-width: 44px;
    }

    .dir-icon {
      font-size: 1.8rem;
      line-height: 1;
    }
    .compact .dir-icon { font-size: 1.4rem; }

    .dir-label {
      font-size: 0.62rem;
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }

    /* ── stats rows (movement) ── */
    .stats { padding: 6px 16px 12px; }
    .compact .stats { padding: 4px 16px 8px; }

    .stat-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 4px 0;
    }
    .compact .stat-row { padding: 3px 0; }

    .stat-label {
      font-size: 0.85rem;
      color: var(--secondary-text-color);
    }
    .compact .stat-label { font-size: 0.8rem; }

    .stat-value {
      font-size: 0.85rem;
      font-weight: 500;
      color: var(--primary-text-color);
    }
    .compact .stat-value { font-size: 0.8rem; }

    /* ── stat boxes ── */
    .stat-boxes {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      padding: 8px 16px 12px;
    }
    .compact .stat-boxes { padding: 6px 16px 8px; gap: 6px; }

    .stat-box {
      min-width: 0;
      background: var(--secondary-background-color, rgba(0,0,0,0.04));
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .stat-box.full-width { grid-column: 1 / -1; }
    .compact .stat-box { padding: 7px 10px; border-radius: 8px; }

    .stat-box-label {
      font-size: 0.72rem;
      color: var(--secondary-text-color);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .stat-box-value {
      font-size: 1.1rem;
      font-weight: 700;
      color: var(--primary-text-color);
      white-space: nowrap;
    }
    .compact .stat-box-value { font-size: 0.95rem; }

    .stat-box-sub {
      font-size: 0.68rem;
      color: var(--secondary-text-color);
      margin-top: 1px;
    }

    /* ── zone breakdown chips ── */
    .zone-breakdown { padding: 4px 16px 12px; }

    .zone-breakdown-title {
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--secondary-text-color);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      padding: 0 0 6px;
    }

    .zone-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }

    .zone-chip {
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 6px 12px;
      border-radius: 20px;
      background: var(--secondary-background-color, rgba(0,0,0,0.04));
      border: 1px solid var(--divider-color, rgba(0,0,0,0.1));
      min-width: 60px;
    }

    .zone-chip-label {
      font-size: 0.68rem;
      color: var(--secondary-text-color);
      white-space: nowrap;
    }

    .zone-chip-value {
      font-size: 0.85rem;
      font-weight: 700;
      color: var(--primary-text-color);
      white-space: nowrap;
    }

    /* ── diagnostic section ── */
    .diag-section { padding: 0 16px 10px; }

    .diag-title {
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--secondary-text-color);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      padding: 6px 0 4px;
    }

    .diag-cols {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0 12px;
    }

    .diag-col-header {
      font-size: 0.72rem;
      font-weight: 600;
      color: var(--secondary-text-color);
      padding: 2px 0 4px;
      border-bottom: 1px solid var(--divider-color, rgba(0,0,0,0.1));
      margin-bottom: 4px;
    }

    .diag-item {
      display: flex;
      flex-direction: column;
      padding: 3px 0;
    }

    .diag-item-label {
      font-size: 0.72rem;
      color: var(--secondary-text-color);
    }

    .diag-item-value {
      font-size: 0.82rem;
      font-weight: 500;
      color: var(--primary-text-color);
    }

    .error-msg {
      padding: 16px;
      color: var(--error-color, #db4437);
      font-size: 14px;
    }
  `;

  // ─── card ────────────────────────────────────────────────────────────────────

  class EntityDistancePairCard extends LitElement {
    static get properties() {
      return {
        hass: { attribute: false },
        _config: { state: true },
      };
    }

    static get styles() { return cardStyles; }

    static getConfigElement() {
      return document.createElement("entity-distance-pair-card-editor");
    }

    static getStubConfig(hass) {
      const pairs = _getPairs(hass);
      const slug = pairs.length > 0 ? pairs[0].slug : "pair_slug"; // placeholder: setConfig requires a slug
      return { slug, ...DEFAULTS };
    }

    setConfig(config) {
      if (!config.slug) throw new Error("entity-distance-pair-card: 'slug' is required.");
      this._config = { ...DEFAULTS, ...config };
    }

    getCardSize() { return this._config?.compact ? 3 : 4; }

    shouldUpdate(changed) {
      if (changed.has("_config")) return true;
      if (!this.hass) return false;
      const old = changed.get("hass");
      if (!old) return true;
      const slug = this._config?.slug;
      if (!slug) return false;
      const watchIds = this._watchIds(slug);
      return watchIds.some(id => old.states?.[id] !== this.hass.states[id]);
    }

    _watchIds(slug) {
      const p = `sensor.${slug}`;
      const base = [
        `binary_sensor.${slug}_in_proximity`,
        `${p}_distance`, `${p}_direction`, `${p}_proximity_zone`,
        `${p}_approach_speed`, `${p}_estimated_arrival_time`,
        `${p}_elevation_difference`,
        `${p}_proximity_duration`, `${p}_proximity_tracking_started`,
        `${p}_proximity_rate`, `${p}_today_proximity_time`,
        `${p}_today_unaccounted_time`, `${p}_last_seen_together`,
        `${p}_today_very_near_time`, `${p}_today_near_time`,
        `${p}_today_medium_time`, `${p}_today_far_time`,
        `${p}_today_very_far_time`,
        `${p}_settings`,
      ];
      const dynamic = Object.keys(this.hass?.states || {}).filter(id =>
        id.startsWith(`${p}_gps_accuracy_`) ||
        id.startsWith(`${p}_last_update_`) ||
        id.startsWith(`${p}_update_count_`)
      );
      const { entityA, entityB } = _pairEntities(this.hass, slug);
      if (entityA) base.push(entityA);
      if (entityB) base.push(entityB);
      return [...base, ...dynamic];
    }

    render() {
      if (!this._config || !this.hass) return html``;
      const { slug } = this._config;

      if (!slug) {
        return html`<ha-card><div class="error-msg">No entity pair configured.</div></ha-card>`;
      }

      const proxState = this.hass.states[`binary_sensor.${slug}_in_proximity`];
      if (!proxState) {
        return html`<ha-card><div class="error-msg">Pair "${slug}" not found. Check integration is loaded.</div></ha-card>`;
      }

      const c = this._config;
      const isProx = proxState.state === "on";
      const noSignal = proxState.state === "unavailable" || proxState.state === "unknown";
      const rawLabel = this._config.title || _pairLabel(this.hass, slug);
      // Bold each name, non-bold the connector and any suffix like " Distance"
      // rawLabel should be "Italo & Dercy" after _pairLabel strips device/sensor name
      const ampIdx = rawLabel.indexOf(" & ");
      const boldLabel = ampIdx >= 0
        ? html`<strong>${rawLabel.slice(0, ampIdx)}</strong><span class="pair-suffix"> &amp; </span><strong>${rawLabel.slice(ampIdx + 3).replace(/\s*distance\s*$/i, "")}</strong>`
        : html`<strong>${rawLabel.replace(/\s*distance\s*$/i, "")}</strong>`;
      const compactClass = c.compact ? "compact" : "";

      const distM = _num(this.hass, slug, "distance", _TO_M);
      const direction = _val(this.hass, slug, "direction");
      const bucket = _val(this.hass, slug, "proximity_zone");
      const speedKmh = _num(this.hass, slug, "approach_speed", _TO_KMH);
      const etaMin = _num(this.hass, slug, "estimated_arrival_time", _TO_MIN);

      // Altitude: read all values from elevation_difference sensor attributes.
      // This avoids constructing entity IDs from entity names (fragile with renames).
      const _elevState = this.hass.states[`sensor.${slug}_elevation_difference`];
      const _elevAttrs = _elevState?.attributes || {};
      const altA = _elevAttrs.altitude_a_m ?? null;
      const altB = _elevAttrs.altitude_b_m ?? null;
      const altDelta = _num(this.hass, slug, "elevation_difference", _TO_M);
      const proxDurMin = _num(this.hass, slug, "proximity_duration", _TO_MIN);
      const proxTrackingStarted = _val(this.hass, slug, "proximity_tracking_started");
      const proxRate = _num(this.hass, slug, "proximity_rate");
      const todayMin = _num(this.hass, slug, "today_proximity_time", _TO_MIN);
      const unaccountedMin = _num(this.hass, slug, "today_unaccounted_time", _TO_MIN);
      const lastSeen = _val(this.hass, slug, "last_seen_together");
      const settings = _val(this.hass, slug, "settings");
      const settingsAttrs = this.hass?.states?.[`sensor.${slug}_settings`]?.attributes || {};

      const showDur = c.show_proximity_duration && proxDurMin !== null;
      const showRate = c.show_proximity_rate && proxRate !== null;
      const showToday = c.show_today_time && todayMin !== null;
      const showLast = c.show_last_seen;
      const showUnaccounted = c.show_unaccounted_time && unaccountedMin !== null && unaccountedMin > 0;
      const showSettings = c.show_settings && settings;
      const hasTimeStats = showDur || showRate || showToday || showLast || showUnaccounted || showSettings;

      const bucketLabel = bucket ? bucket.replace(/_/g, " ") : null;
      const zoneColor = bucket ? _zoneColor(bucket) : null;
      const dirColor = _dirColor(direction);

      // Entity states
      const { entityA, entityB } = _pairEntities(this.hass, slug);
      const nameA = entityA ? (this.hass.states[entityA]?.attributes?.friendly_name || entityA.replace(/^[^.]+\./, "").replace(/_/g, " ").replace(/\b\w/g, x => x.toUpperCase())) : null;
      const nameB = entityB ? (this.hass.states[entityB]?.attributes?.friendly_name || entityB.replace(/^[^.]+\./, "").replace(/_/g, " ").replace(/\b\w/g, x => x.toUpperCase())) : null;
      const stateA = _entityStateLabel(this.hass, entityA);
      const stateB = _entityStateLabel(this.hass, entityB);

      return html`
        <ha-card class="${compactClass}">
          <!-- header -->
          <div class="card-header">
            <div class="pair-title">
              <span class="pair-title-icon">📍</span>
              <span class="pair-title-text">${boldLabel}</span>
            </div>
            ${c.show_proximity_badge ? html`
              <span class="prox-badge ${noSignal ? "nosignal" : isProx ? "on" : "off"}">
                ${noSignal ? "No signal" : isProx ? "In Proximity" : "Not in Proximity"}
              </span>` : nothing}
          </div>

          <div class="divider"></div>

          <!-- hero: distance + direction -->
          ${c.show_distance || c.show_direction ? html`
            <div class="hero">
              ${c.show_distance ? html`
                <div class="distance-block">
                  <div class="distance-value" style="${zoneColor ? `color:${zoneColor}` : ""}">${_formatDistance(distM)}</div>
                  ${c.show_zone && bucketLabel ? html`<div class="zone-label" style="${zoneColor ? `color:${zoneColor};opacity:0.8` : ""}">${bucketLabel}</div>` : nothing}
                </div>` : nothing}
              ${c.show_direction && direction ? html`
                <div class="direction-block" style="color:${dirColor}">
                  <div class="dir-icon">${_dirIcon(direction)}</div>
                  <div class="dir-label">${direction}</div>
                </div>` : nothing}
            </div>
            <div class="divider"></div>` : nothing}

          <!-- entity state badges -->
          ${c.show_entity_states && (stateA || stateB) ? html`
            <div class="entity-states">
              ${stateA && nameA ? html`
                <div class="entity-state-badge">
                  <span class="entity-state-name">${nameA}</span>
                  <span class="entity-state-sep">·</span>
                  <span class="entity-state-value">${stateA}</span>
                </div>` : nothing}
              ${stateB && nameB ? html`
                <div class="entity-state-badge">
                  <span class="entity-state-name">${nameB}</span>
                  <span class="entity-state-sep">·</span>
                  <span class="entity-state-value">${stateB}</span>
                </div>` : nothing}
            </div>
          ` : nothing}

          <!-- movement stat boxes -->
          ${this._hasMovementStats(speedKmh, etaMin, direction, altA, altB) ? html`
            <div class="stat-boxes">
              ${c.show_speed && speedKmh !== null ? html`
                <div class="stat-box" style="background:rgba(14,165,233,0.1);border:1px solid rgba(14,165,233,0.25)">
                  <span class="stat-box-label">💨 ${direction === "diverging" ? "Diverging speed" : "Approach speed"}</span>
                  <span class="stat-box-value" style="color:#0284c7">${speedKmh.toFixed(1)} km/h</span>
                </div>` : nothing}
              ${c.show_eta && direction === "approaching" && etaMin !== null ? html`
                <div class="stat-box" style="background:rgba(168,85,247,0.1);border:1px solid rgba(168,85,247,0.25)">
                  <span class="stat-box-label">⏱ ETA</span>
                  <span class="stat-box-value" style="color:#9333ea">${_formatMinutes(etaMin)}</span>
                </div>` : nothing}
              ${c.show_altitude && (altA !== null || altB !== null) ? html`
                <div class="stat-box full-width" style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.25)">
                  <span class="stat-box-label">⛰ Altitude${altDelta !== null ? ` · Δ${altDelta < 0 ? "−" : ""}${Math.abs(altDelta).toFixed(0)}m` : ""}</span>
                  <span class="stat-box-value" style="color:#16a34a">
                    ${altA !== null ? altA.toFixed(0) : "?"}m / ${altB !== null ? altB.toFixed(0) : "?"}m
                  </span>
                </div>` : nothing}
            </div>
            ${hasTimeStats || this._hasDiagnostics() ? html`<div class="divider"></div>` : nothing}
          ` : nothing}

          <!-- time-together stat boxes -->
          ${hasTimeStats ? html`${(() => {
            const todayLastCount = [showToday, showLast].filter(Boolean).length;
            const durRateCount = [showDur, showRate].filter(Boolean).length;
            return html`
              <div class="stat-boxes">
                ${showDur ? html`
                  <div class="stat-box ${durRateCount === 1 ? "full-width" : ""}" style="background:rgba(99,102,241,0.12);border:1px solid rgba(99,102,241,0.25)">
                    <span class="stat-box-label">⏳ Proximity duration</span>
                    <span class="stat-box-value" style="color:#6366f1">${_formatMinutes(proxDurMin)}</span>
                    ${proxTrackingStarted ? html`<span class="stat-box-sub">since ${_formatDate(proxTrackingStarted)}</span>` : nothing}
                  </div>` : nothing}
                ${showRate ? html`
                  <div class="stat-box ${durRateCount === 1 ? "full-width" : ""}" style="background:rgba(99,102,241,0.08);border:1px solid rgba(99,102,241,0.2)">
                    <span class="stat-box-label">📊 Proximity rate</span>
                    <span class="stat-box-value" style="color:#6366f1">${proxRate.toFixed(1)}%</span>
                    <span class="stat-box-sub">of time since tracking started</span>
                  </div>` : nothing}
                ${showToday ? html`
                  <div class="stat-box ${todayLastCount === 1 ? "full-width" : ""}" style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.25)">
                    <span class="stat-box-label">📅 Together today</span>
                    <span class="stat-box-value" style="color:#16a34a">${_formatMinutes(todayMin)}</span>
                  </div>` : nothing}
                ${showLast ? html`
                  <div class="stat-box ${todayLastCount === 1 ? "full-width" : ""}" style="background:rgba(251,146,60,0.1);border:1px solid rgba(251,146,60,0.25)">
                    <span class="stat-box-label">👁 Last seen together</span>
                    <span class="stat-box-value" style="color:#ea580c">${isProx ? "Together now" : _formatTs(lastSeen)}</span>
                  </div>` : nothing}
                ${showUnaccounted ? html`
                  <div class="stat-box full-width" style="background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.35)">
                    <span class="stat-box-label">⚠ No data today</span>
                    <span class="stat-box-value" style="color:#d97706">${_formatMinutes(unaccountedMin)}</span>
                    <span class="stat-box-sub">gap since last calculation</span>
                  </div>` : nothing}
                ${showSettings ? html`
                  <div class="stat-box full-width" style="background:rgba(99,102,241,0.08);border:1px solid rgba(99,102,241,0.25)">
                    <span class="stat-box-label">⚙ Settings</span>
                    <span class="stat-box-value" style="color:#4338ca;font-size:13px;font-family:ui-monospace,monospace;line-height:1.5;white-space:normal;word-break:break-word">
                      <div>proximity ≤ ${settingsAttrs.proximity_threshold_m ?? "?"}m (${settingsAttrs.proximity_zone ?? "?"}) · debounce ${settingsAttrs.debounce_s ?? "?"}s</div>
                      <div style="opacity:0.85">zones ${settingsAttrs.zone_very_near_m ?? "?"}/${settingsAttrs.zone_near_m ?? "?"}/${settingsAttrs.zone_mid_m ?? "?"}/${settingsAttrs.zone_far_m ?? "?"}m</div>
                    </span>
                    <span class="stat-box-sub">proximity threshold · debounce · zones</span>
                  </div>` : nothing}
              </div>`;
          })()}
            ${c.show_today_zone_times ? nothing : (this._hasDiagnostics() ? html`<div class="divider"></div>` : nothing)}
          ` : nothing}

          <!-- zone breakdown chips -->
          ${c.show_today_zone_times ? html`
            <div class="zone-breakdown">
              <div class="zone-breakdown-title">🗺 Time by zone today</div>
              <div class="zone-chips">
                ${["very_near", "near", "mid", "far", "very_far"].map(z => {
                  const suffixMap = { very_near: "today_very_near_time", near: "today_near_time", mid: "today_medium_time", far: "today_far_time", very_far: "today_very_far_time" };
                  const suffix = suffixMap[z];
                  const min = _num(this.hass, slug, suffix, _TO_MIN);
                  if (min === null || min === 0) return nothing;
                  const zLabel = z === "mid" ? "Medium" : z.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
                  const zc = _zoneColor(z);
                  return html`
                    <div class="zone-chip" style="background:${zc}18;border-color:${zc}44">
                      <span class="zone-chip-label">${zLabel}</span>
                      <span class="zone-chip-value" style="color:${zc}">${_formatMinutes(min)}</span>
                    </div>`;
                })}
              </div>
            </div>
            ${this._hasDiagnostics() ? html`<div class="divider"></div>` : nothing}
          ` : nothing}

          <!-- diagnostics -->
          ${this._hasDiagnostics() ? html`
            <div class="diag-section">
              <div class="diag-title">🔬 Diagnostics</div>
              ${this._renderDiagCols(slug, c)}
            </div>
          ` : nothing}

        </ha-card>
      `;
    }

    _diagItem(label, value) {
      return html`
        <div class="diag-item">
          <span class="diag-item-label">${label}</span>
          <span class="diag-item-value">${value}</span>
        </div>`;
    }

    // Get person name from entity_id basename.
    _personNameFromId(entityId) {
      if (!entityId) return null;
      const s = this.hass.states[entityId];
      if (s?.attributes?.friendly_name) return s.attributes.friendly_name;
      return entityId.replace(/^[^.]+\./, "").replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
    }

    // Returns { a: {metric, val}, b: {metric, val} } ordered by entity_a/entity_b from distance sensor.
    _diagSplit(slug, prefix, unit, isTs) {
      const p = `sensor.${slug}_${prefix}`;
      const { entityA, entityB } = _pairEntities(this.hass, slug);
      const nameA = entityA ? this._personNameFromId(entityA) : null;
      const nameB = entityB ? this._personNameFromId(entityB) : null;

      const ids = Object.keys(this.hass.states).filter(id => id.startsWith(p));

      const _parse = (id) => {
        const s = this.hass.states[id];
        const rawVal = s && s.state !== "unknown" && s.state !== "unavailable" ? s.state : null;
        let val;
        if (isTs) {
          val = _formatTs(s?.state);
        } else {
          const num = rawVal !== null ? parseFloat(rawVal) : NaN;
          const u = unit && (s?.attributes?.unit_of_measurement || unit); // "" = unitless
          const isInt = u === "" && !isNaN(num) && Number.isInteger(num);
          val = rawVal === null ? "—" : (!isNaN(num)
            ? `${isInt ? num : num.toFixed(1)}${u ? " " + u : ""}`
            : `${rawVal}${u ? " " + u : ""}`);
        }
        return { val };
      };

      // Match IDs to A/B by the owner name each sensor carries in its friendly name,
      // "GPS Accuracy (Alice)". Slugifying the name instead breaks on accents and
      // punctuation, and "update_count_last_30_min_<name>" never matched at all.
      const owner = (id) => /\(([^()]*)\)\s*$/.exec(this.hass.states[id]?.attributes?.friendly_name || "")?.[1];
      let idA = null, idB = null;
      if (nameA !== nameB) {
        idA = ids.find(id => owner(id) === nameA) || null;
        idB = ids.find(id => owner(id) === nameB) || null;
      }
      // Names not found (renamed entity, identical names): fall back to creation order.
      if (!idA || !idB) { idA = ids[0] || null; idB = ids[1] || null; }

      return {
        a: idA ? _parse(idA) : null,
        b: idB ? _parse(idB) : null,
        nameA, nameB,
      };
    }

    _renderDiagCols(slug, c) {
      const rowsA = [], rowsB = [];
      let nameA = null, nameB = null;

      const addSplit = (prefix, label, unit, isTs) => {
        const r = this._diagSplit(slug, prefix, unit, isTs);
        if (!nameA && r.nameA) nameA = r.nameA;
        if (!nameB && r.nameB) nameB = r.nameB;
        if (r.a) rowsA.push({ metric: label, val: r.a.val });
        if (r.b) rowsB.push({ metric: label, val: r.b.val });
      };

      if (c.show_gps_accuracy) addSplit("gps_accuracy_", "📡 GPS Accuracy", "m", false);
      if (c.show_last_update) addSplit("last_update_", "🕐 Last Update", "", true);
      if (c.show_update_count) addSplit("update_count_", "🔄 Updates (30 min)", "", false);

      if (!rowsA.length && !rowsB.length) return nothing;

      return html`
        <div class="diag-cols">
          <div>
            ${nameA ? html`<div class="diag-col-header">${nameA}</div>` : nothing}
            ${rowsA.map(r => this._diagItem(r.metric, r.val))}
          </div>
          <div>
            ${nameB ? html`<div class="diag-col-header">${nameB}</div>` : nothing}
            ${rowsB.map(r => this._diagItem(r.metric, r.val))}
          </div>
        </div>`;
    }

    _hasMovementStats(speedKmh, etaMin, direction, altA, altB) {
      const c = this._config;
      const hasSpeed = c.show_speed && speedKmh !== null;
      const hasEta = c.show_eta && direction === "approaching" && etaMin !== null;
      const hasAlt = c.show_altitude && (altA !== null || altB !== null);
      return hasSpeed || hasEta || hasAlt;
    }

    _hasDiagnostics() {
      const c = this._config;
      return c.show_gps_accuracy || c.show_last_update || c.show_update_count;
    }
  }

  customElements.define("entity-distance-pair-card", EntityDistancePairCard);

  // ─── editor ──────────────────────────────────────────────────────────────────

  class EntityDistancePairCardEditor extends LitElement {
    static get properties() {
      return {
        hass: { attribute: false },
        _config: { state: true },
      };
    }

    static get styles() {
      return css`
        .editor { padding: 16px; }
        .section-title {
          font-size: 0.75rem;
          font-weight: 600;
          text-transform: uppercase;
          letter-spacing: 0.06em;
          color: var(--secondary-text-color);
          margin: 16px 0 8px;
          padding-bottom: 4px;
          border-bottom: 1px solid var(--divider-color, #e0e0e0);
        }
        .section-title:first-child { margin-top: 0; }
        .row { margin-bottom: 10px; }
        .row label {
          display: block;
          font-size: 0.85rem;
          font-weight: 500;
          margin-bottom: 4px;
          color: var(--primary-text-color);
        }
        select, input[type="text"] {
          width: 100%;
          padding: 8px;
          border: 1px solid var(--divider-color, #ccc);
          border-radius: 4px;
          box-sizing: border-box;
          background: var(--card-background-color, #fff);
          color: var(--primary-text-color, #212121);
          font-size: 0.9rem;
        }
        .check-row {
          display: flex;
          align-items: center;
          gap: 8px;
          padding: 3px 0;
          cursor: pointer;
        }
        .check-row input[type="checkbox"] { width: 16px; height: 16px; cursor: pointer; }
        .check-row span { font-size: 0.88rem; color: var(--primary-text-color); }
      `;
    }

    setConfig(config) { this._config = config; }

    _update(key, value) {
      if (!this._config) return;
      const cfg = { ...this._config, [key]: value };
      if (value === undefined) delete cfg[key];
      this._config = cfg;
      this.dispatchEvent(new CustomEvent("config-changed", {
        detail: { config: this._config },
        bubbles: true,
        composed: true,
      }));
    }

    _check(key, e) { this._update(key, e.target.checked); }
    _input(key, e) { this._update(key, e.target.value || undefined); }
    _select(key, e) { this._update(key, e.target.value); }

    _checkRow(key, label) {
      return html`
        <label class="check-row">
          <input type="checkbox" .checked=${(this._config[key] ?? DEFAULTS[key]) === true}
            @change=${e => this._check(key, e)} />
          <span>${label}</span>
        </label>`;
    }

    render() {
      if (!this._config || !this.hass) return html``;
      const pairs = _getPairs(this.hass);

      return html`
        <div class="editor">

          <div class="section-title">Entity Pair</div>
          <div class="row">
            <label>Pair</label>
            ${pairs.length === 0 ? html`
              <input type="text" .value=${this._config.slug || ""}
                placeholder="No pairs found — check integration"
                @input=${e => this._input("slug", e)} />
            ` : html`
              <select .value=${this._config.slug || ""}
                @change=${e => this._select("slug", e)}>
                ${pairs.map(p => html`
                  <option value=${p.slug} ?selected=${this._config.slug === p.slug}>
                    ${p.label}
                  </option>`)}
              </select>
            `}
          </div>
          <div class="row">
            <label>Title (optional)</label>
            <input type="text" .value=${this._config.title || ""}
              placeholder="Leave blank to use pair name"
              @input=${e => this._input("title", e)} />
          </div>

          <div class="section-title">Main Display</div>
          ${this._checkRow("show_distance", "Show distance")}
          ${this._checkRow("show_direction", "Show direction (approaching / diverging / stationary)")}
          ${this._checkRow("show_zone", "Show proximity zone label (Very Near … Very Far)")}
          ${this._checkRow("show_proximity_badge", "Show proximity badge (In Proximity / Not in Proximity)")}

          <div class="section-title">Movement</div>
          ${this._checkRow("show_speed", "Show approach speed (km/h)")}
          ${this._checkRow("show_eta", "Show ETA (only when approaching)")}
          ${this._checkRow("show_altitude", "Show altitude (A / delta / B) — requires mobile app GPS")}

          <div class="section-title">Time Together</div>
          ${this._checkRow("show_proximity_duration", "Show total proximity duration")}
          ${this._checkRow("show_proximity_rate", "Show proximity rate % (duration ÷ time since tracking started)")}
          ${this._checkRow("show_today_time", "Show time together today")}
          ${this._checkRow("show_last_seen", "Show last seen together")}
          ${this._checkRow("show_today_zone_times", "Show today's time per zone (Very Near, Near, …)")}
          ${this._checkRow("show_unaccounted_time", "Show data gap warning (time since last calculation)")}
          ${this._checkRow("show_settings", "Show proximity settings summary (proximity threshold · debounce · zones)")}

          <div class="section-title">People</div>
          ${this._checkRow("show_entity_states", "Show entity states (Home / Away / zone)")}

          <div class="section-title">Diagnostics</div>
          ${this._checkRow("show_gps_accuracy", "Show GPS accuracy (A & B)")}
          ${this._checkRow("show_last_update", "Show last update time (A & B)")}
          ${this._checkRow("show_update_count", "Show update count — last 30 min (A & B)")}

          <div class="section-title">Layout</div>
          ${this._checkRow("compact", "Compact mode")}

        </div>
      `;
    }
  }

  customElements.define("entity-distance-pair-card-editor", EntityDistancePairCardEditor);

}); // end whenDefined — load-bearing anchor for tests/frontend harness, do not reword
