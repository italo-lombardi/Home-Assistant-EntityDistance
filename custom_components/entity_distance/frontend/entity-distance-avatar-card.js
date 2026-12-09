/**
 * Entity Distance People Card
 * Lovelace custom card for the Entity Distance integration.
 * People-focused layout: two avatars side-by-side with distance in the middle.
 */

const PEOPLE_CARD_VERSION = "0.5.0";

console.info(
  `%c ENTITY-DISTANCE-AVATAR-CARD %c v${PEOPLE_CARD_VERSION} %c — github.com/italo-lombardi`,
  "color: white; background: #9c27b0; font-weight: bold; padding: 2px 6px; border-radius: 3px 0 0 3px;",
  "color: #9c27b0; background: #f3e5f5; font-weight: bold; padding: 2px 6px;",
  "color: #9e9e9e; background: #f3e5f5; padding: 2px 6px; border-radius: 0 3px 3px 0;"
);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "entity-distance-avatar-card",
  name: "Entity Distance — Avatar Card",
  description: "Shows two people's avatars side-by-side with distance, direction, and proximity stats for a configured entity pair.",
  preview: true,
  documentationURL: "https://github.com/italo-lombardi/Home-Assistant-EntityDistance",
});

customElements.whenDefined("ha-panel-lovelace").then(() => {
  if (customElements.get("entity-distance-avatar-card")) return;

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

  function _val(hass, slug, suffix, fallback = null) {
    const s = hass.states[`sensor.${slug}_${suffix}`] || null;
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
    return isNaN(n) ? null : n * (toBase?.[hass.states[`sensor.${slug}_${suffix}`].attributes?.unit_of_measurement] ?? 1);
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

  function _formatDate(isoStr) {
    if (!isoStr || isoStr === "unknown" || isoStr === "unavailable") return null;
    const d = new Date(isoStr);
    if (isNaN(d.getTime())) return null;
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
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
    if (dir === "approaching") return "var(--edpc-approach, #4caf50)";
    if (dir === "diverging") return "var(--edpc-diverge, #f44336)";
    return "var(--secondary-text-color)";
  }

  /** Generate a deterministic hue from a string for initials avatars. */
  function _nameHue(name) {
    let hash = 0;
    for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
    return Math.abs(hash) % 360;
  }

  /** Get 1-2 initials from a friendly_name or entity_id. */
  function _initials(name) {
    if (!name) return "?";
    const words = name.trim().split(/[\s_]+/).filter(Boolean);
    if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
    return (words[0][0] + words[words.length - 1][0]).toUpperCase();
  }

  /**
   * Derive a display name for one side of the pair.
   * Priority: friendly_name of the entity, then entity_id basename.
   */
  function _personName(hass, entityId) {
    if (!entityId) return null;
    const state = hass.states[entityId];
    if (state?.attributes?.friendly_name) return state.attributes.friendly_name;
    // strip domain
    return entityId.replace(/^[^.]+\./, "").replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());
  }

  const SAFE_SCHEMES = /^(https?:\/\/|\/\/|\/)/;

  // ─── card defaults (also read by the editor so absent keys show their real value) ─

  const DEFAULTS = {
    title: "",
    show_direction: true,
    show_zone: true,
    show_proximity_badge: true,
    show_speed: true,
    show_eta: true,
    show_altitude: false,
    show_today_time: true,
    show_proximity_duration: false,
    show_last_seen: false,
    show_proximity_rate: false,
    show_unaccounted_time: false,
    show_settings: false,
    show_entity_states: true,
    compact: false,
  };

  // ─── card styles ─────────────────────────────────────────────────────────────

  const cardStyles = css`
    :host {
      --edpc-approach: #4caf50;
      --edpc-diverge: #f44336;
      --edpc-proximity-on: #4caf50;
      --edpc-proximity-off: #9e9e9e;
      --edpc-divider: var(--divider-color, rgba(0,0,0,0.12));
      --edpc-avatar-size: 68px;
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

    .pair-title-icon { font-size: 1.2rem; flex-shrink: 0; }

    .pair-title-text {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-size: 16px;
      color: var(--primary-text-color);
    }
    .pair-title-text strong { font-weight: 700; }
    .pair-title-text .pair-suffix { font-weight: 400; color: var(--secondary-text-color); }

    .prox-badge {
      font-size: 0.72rem;
      font-weight: 600;
      padding: 3px 10px;
      border-radius: 12px;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .prox-badge.on  { background: #4caf5022; color: var(--edpc-proximity-on);  border: 1px solid #4caf5055; }
    .prox-badge.off { background: #9e9e9e18; color: var(--edpc-proximity-off); border: 1px solid #9e9e9e44; }
    .prox-badge.nosignal { background: #9e9e9e18; color: var(--secondary-text-color); border: 1px solid #9e9e9e44; }

    .divider { height: 1px; background: var(--edpc-divider); margin: 0 16px; }

    /* ── hero ── */
    .hero {
      display: flex;
      align-items: center;
      padding: 16px 16px 12px;
      gap: 0;
    }
    .compact .hero { padding: 10px 16px 8px; }

    .person-col {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      flex: 0 0 auto;
      width: 92px;
    }
    .person-col.clickable {
      cursor: pointer;
      border-radius: 10px;
      transition: background-color 120ms ease;
      outline: none;
    }
    .person-col.clickable:hover,
    .person-col.clickable:focus-visible {
      background: var(--secondary-background-color, rgba(0, 0, 0, 0.06));
    }

    .avatar-wrap {
      width: var(--edpc-avatar-size);
      height: var(--edpc-avatar-size);
      border-radius: 50%;
      overflow: hidden;
      border: 2px solid var(--divider-color, rgba(0,0,0,0.15));
      flex-shrink: 0;
      box-shadow: 0 2px 8px rgba(0,0,0,0.12);
    }
    .avatar-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }

    .avatar-initials {
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 1.3rem;
      font-weight: 700;
      color: #fff;
      letter-spacing: 0.03em;
    }

    .person-name {
      font-size: 0.88rem;
      font-weight: 600;
      color: var(--primary-text-color);
      text-align: center;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 84px;
    }
    .compact .person-name { font-size: 0.8rem; }

    .person-state {
      font-size: 0.7rem;
      color: var(--secondary-text-color);
      background: var(--secondary-background-color, rgba(0,0,0,0.05));
      padding: 2px 8px;
      border-radius: 10px;
      white-space: normal;
      word-break: break-word;
      max-width: 88px;
      text-align: center;
    }

    /* ── middle connector ── */
    .middle {
      flex: 1;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
      padding: 0 4px;
      min-width: 0;
      position: relative;
    }

    .connector-line {
      position: absolute;
      top: calc(var(--edpc-avatar-size) / 2 - 16px);
      left: 0;
      right: 0;
      height: 1px;
      background: var(--edpc-divider);
      z-index: 0;
    }

    .distance-bubble {
      position: relative;
      z-index: 1;
      background: var(--card-background-color, #fff);
      border: 1px solid var(--divider-color, rgba(0,0,0,0.15));
      border-radius: 20px;
      padding: 4px 12px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 1px;
      box-shadow: 0 1px 4px rgba(0,0,0,0.08);
    }

    .distance-value {
      font-size: 1.2rem;
      font-weight: 700;
      line-height: 1;
      white-space: nowrap;
    }
    .compact .distance-value { font-size: 1rem; }

    .dir-row {
      display: flex;
      align-items: center;
      gap: 3px;
    }

    .dir-icon { font-size: 0.9rem; line-height: 1; }

    .dir-label {
      font-size: 0.62rem;
      text-transform: capitalize;
      white-space: nowrap;
    }

    .zone-label {
      font-size: 0.65rem;
      text-transform: capitalize;
      white-space: nowrap;
    }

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
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 2px;
      background: var(--secondary-background-color, rgba(0,0,0,0.04));
    }
    .compact .stat-box { padding: 7px 10px; border-radius: 8px; }
    .stat-box.full-width { grid-column: 1 / -1; }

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
      white-space: nowrap;
    }
    .compact .stat-box-value { font-size: 0.95rem; }

    .stat-box-sub {
      font-size: 0.68rem;
      color: var(--secondary-text-color);
      margin-top: 1px;
    }

    .error-msg {
      padding: 16px;
      color: var(--error-color, #db4437);
      font-size: 14px;
    }
  `;

  // ─── card ────────────────────────────────────────────────────────────────────

  class EntityDistanceAvatarCard extends LitElement {
    static get properties() {
      return {
        hass: { attribute: false },
        _config: { state: true },
      };
    }

    static get styles() { return cardStyles; }

    static getConfigElement() {
      return document.createElement("entity-distance-avatar-card-editor");
    }

    static getStubConfig(hass) {
      const pairs = _getPairs(hass);
      const slug = pairs.length > 0 ? pairs[0].slug : "pair_slug"; // placeholder: setConfig requires a slug
      return { slug, ...DEFAULTS };
    }

    setConfig(config) {
      if (!config.slug) throw new Error("entity-distance-avatar-card: 'slug' is required.");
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
      const ids = [
        `binary_sensor.${slug}_in_proximity`,
        `${p}_distance`, `${p}_direction`, `${p}_proximity_zone`,
        `${p}_approach_speed`, `${p}_estimated_arrival_time`,
        `${p}_elevation_difference`,
        `binary_sensor.${slug}_same_altitude`,
        `${p}_proximity_duration`, `${p}_proximity_tracking_started`,
        `${p}_proximity_rate`, `${p}_today_proximity_time`,
        `${p}_today_unaccounted_time`, `${p}_last_seen_together`,
        `${p}_settings`,
      ];
      const pair = _pairEntities(this.hass, slug);
      const entityA = this._config?.entity_a || pair.entityA;
      const entityB = this._config?.entity_b || pair.entityB;
      if (entityA) ids.push(entityA);
      if (entityB) ids.push(entityB);
      return ids;
    }

    // Derive pair member names from the pair label (best-effort) if entity_a/b not set.
    _pairNames(slug) {
      const label = _pairLabel(this.hass, slug);
      const parts = label.split(/\s*[&]\s*/);
      return {
        nameA: parts[0]?.trim() || "A",
        nameB: parts[1]?.trim() || "B",
      };
    }

    _renderAvatar(entityId, fallbackName) {
      const hue = _nameHue(fallbackName || entityId || "?");
      if (entityId && this.hass.states[entityId]) {
        const state = this.hass.states[entityId];
        const pic = state.attributes?.entity_picture;
        if (pic && SAFE_SCHEMES.test(pic)) {
          return html`
            <div class="avatar-wrap">
              <img src="${pic}" alt="${fallbackName}" />
            </div>`;
        }
      }
      // Initials fallback
      const name = (entityId && _personName(this.hass, entityId)) || fallbackName || "?";
      const initials = _initials(name);
      return html`
        <div class="avatar-wrap">
          <div class="avatar-initials"
            style="background: hsl(${hue}, 50%, 45%)">
            ${initials}
          </div>
        </div>`;
    }

    /** Open HA's more-info dialog for the clicked entity (person/device_tracker/zone). */
    _openEntityMoreInfo(entityId) {
      if (typeof entityId !== "string" || !entityId) return;
      this.dispatchEvent(
        new CustomEvent("hass-more-info", {
          detail: { entityId },
          bubbles: true,
          composed: true,
        })
      );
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
      const title = c.title || _pairLabel(this.hass, slug);
      const ampIdx = title.indexOf(" & ");
      const boldTitle = ampIdx >= 0
        ? html`<strong>${title.slice(0, ampIdx)}</strong><span class="pair-suffix"> &amp; </span><strong>${title.slice(ampIdx + 3)}</strong>`
        : html`<strong>${title}</strong>`;
      const compactClass = c.compact ? "compact" : "";

      const distM = _num(this.hass, slug, "distance", _TO_M);
      const direction = _val(this.hass, slug, "direction");
      const bucket = _val(this.hass, slug, "proximity_zone");
      const speedKmh = _num(this.hass, slug, "approach_speed", _TO_KMH);
      const etaMin = _num(this.hass, slug, "estimated_arrival_time", _TO_MIN);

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

      const bucketLabel = bucket ? bucket.replace(/_/g, " ") : null;
      const zoneColor = bucket ? _zoneColor(bucket) : null;
      const dirColor = _dirColor(direction);

      const { nameA, nameB } = this._pairNames(slug);
      const pair = _pairEntities(this.hass, slug);
      // entity_a/entity_b: absent/"" = the pair's own entity, "none" = no entity (initials).
      const entityA = c.entity_a === "none" ? null : c.entity_a || pair.entityA || null;
      const entityB = c.entity_b === "none" ? null : c.entity_b || pair.entityB || null;
      const displayNameA = (entityA && _personName(this.hass, entityA)) || nameA;
      const displayNameB = (entityB && _personName(this.hass, entityB)) || nameB;

      // Entity states
      const stateA = _entityStateLabel(this.hass, entityA);
      const stateB = _entityStateLabel(this.hass, entityB);

      // Stat boxes
      const showDur = c.show_proximity_duration && proxDurMin !== null;
      const showRate = c.show_proximity_rate && proxRate !== null;
      const showToday = c.show_today_time && todayMin !== null;
      const showSpeed = c.show_speed && speedKmh !== null;
      const showEta = c.show_eta && direction === "approaching" && etaMin !== null;
      const showAlt = c.show_altitude && (altA !== null || altB !== null);
      const showLast = c.show_last_seen;
      const showUnaccounted = c.show_unaccounted_time && unaccountedMin !== null && unaccountedMin > 0;
      const showSettings = c.show_settings && settings;
      const hasStats = showDur || showRate || showToday || showSpeed || showEta || showAlt || showLast || showUnaccounted || showSettings;

      return html`
        <ha-card class="${compactClass}">

          <!-- title -->
          <div class="card-header">
            <div class="pair-title">
              <span class="pair-title-icon">👥</span>
              <span class="pair-title-text">${boldTitle}</span>
            </div>
            ${c.show_proximity_badge ? html`
              <span class="prox-badge ${noSignal ? "nosignal" : isProx ? "on" : "off"}">
                ${noSignal ? "No signal" : isProx ? "In Proximity" : "Not in Proximity"}
              </span>` : nothing}
          </div>

          <div class="divider"></div>

          <!-- hero: avatar A — distance — avatar B -->
          <div class="hero">
            <!-- person A -->
            <div class="person-col ${entityA ? "clickable" : ""}"
              role=${entityA ? "button" : nothing}
              tabindex=${entityA ? "0" : nothing}
              @click=${entityA ? () => this._openEntityMoreInfo(entityA) : nothing}
              @keydown=${entityA
                ? (e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      this._openEntityMoreInfo(entityA);
                    }
                  }
                : nothing}>
              ${this._renderAvatar(entityA, displayNameA)}
              <span class="person-name">${displayNameA}</span>
              ${c.show_entity_states && stateA ? html`<span class="person-state">${stateA}</span>` : nothing}
            </div>

            <!-- middle: connector + distance bubble + direction -->
            <div class="middle">
              <div class="connector-line"></div>
              <div class="distance-bubble">
                <span class="distance-value" style="${zoneColor ? `color:${zoneColor}` : ""}">
                  ${_formatDistance(distM)}
                </span>
                ${(c.show_direction || c.show_zone) ? html`
                  <div class="dir-row" style="color:${dirColor}">
                    ${c.show_direction && direction ? html`
                      <span class="dir-icon">${_dirIcon(direction)}</span>
                      <span class="dir-label">${direction}</span>
                    ` : nothing}
                  </div>` : nothing}
                ${c.show_zone && bucketLabel ? html`
                  <div class="zone-label" style="${zoneColor ? `color:${zoneColor}` : ""}">${bucketLabel}</div>
                ` : nothing}
              </div>
            </div>

            <!-- person B -->
            <div class="person-col ${entityB ? "clickable" : ""}"
              role=${entityB ? "button" : nothing}
              tabindex=${entityB ? "0" : nothing}
              @click=${entityB ? () => this._openEntityMoreInfo(entityB) : nothing}
              @keydown=${entityB
                ? (e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      this._openEntityMoreInfo(entityB);
                    }
                  }
                : nothing}>
              ${this._renderAvatar(entityB, displayNameB)}
              <span class="person-name">${displayNameB}</span>
              ${c.show_entity_states && stateB ? html`<span class="person-state">${stateB}</span>` : nothing}
            </div>
          </div>

          ${hasStats ? html`<div class="divider"></div>` : nothing}

          <!-- stat boxes -->
          ${hasStats ? html`
            <div class="stat-boxes">
              ${showDur ? html`
                <div class="stat-box full-width"
                  style="background:rgba(99,102,241,0.12);border:1px solid rgba(99,102,241,0.25)">
                  <span class="stat-box-label">⏳ Proximity duration</span>
                  <span class="stat-box-value" style="color:#6366f1">${_formatMinutes(proxDurMin)}</span>
                  ${proxTrackingStarted ? html`<span class="stat-box-sub">since ${_formatDate(proxTrackingStarted)}</span>` : nothing}
                </div>` : nothing}
              ${showRate ? html`
                <div class="stat-box full-width"
                  style="background:rgba(99,102,241,0.08);border:1px solid rgba(99,102,241,0.2)">
                  <span class="stat-box-label">📊 Proximity rate</span>
                  <span class="stat-box-value" style="color:#6366f1">${proxRate.toFixed(1)}%</span>
                  <span class="stat-box-sub">of time since tracking started</span>
                </div>` : nothing}
              ${showToday ? html`
                <div class="stat-box ${showToday && !showLast ? "full-width" : ""}"
                  style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.25)">
                  <span class="stat-box-label">📅 Together today</span>
                  <span class="stat-box-value" style="color:#16a34a">${_formatMinutes(todayMin)}</span>
                </div>` : nothing}
              ${showLast ? html`
                <div class="stat-box ${showLast && !showToday ? "full-width" : ""}"
                  style="background:rgba(251,146,60,0.1);border:1px solid rgba(251,146,60,0.25)">
                  <span class="stat-box-label">👁 Last seen together</span>
                  <span class="stat-box-value" style="color:#ea580c">${isProx ? "Together now" : _formatTs(lastSeen)}</span>
                </div>` : nothing}
              ${showSpeed ? html`
                <div class="stat-box ${showSpeed && !showEta ? "full-width" : ""}"
                  style="background:rgba(14,165,233,0.1);border:1px solid rgba(14,165,233,0.25)">
                  <span class="stat-box-label">💨 ${direction === "diverging" ? "Diverging speed" : "Approach speed"}</span>
                  <span class="stat-box-value" style="color:#0284c7">${speedKmh.toFixed(1)} km/h</span>
                </div>` : nothing}
              ${showEta ? html`
                <div class="stat-box ${showEta && !showSpeed ? "full-width" : ""}"
                  style="background:rgba(168,85,247,0.1);border:1px solid rgba(168,85,247,0.25)">
                  <span class="stat-box-label">⏱ ETA</span>
                  <span class="stat-box-value" style="color:#9333ea">${_formatMinutes(etaMin)}</span>
                </div>` : nothing}
              ${showAlt ? html`
                <div class="stat-box full-width" style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.25)">
                  <span class="stat-box-label">⛰ Altitude${altDelta !== null ? ` · Δ${altDelta < 0 ? "−" : ""}${Math.abs(altDelta).toFixed(0)}m` : ""}</span>
                  <span class="stat-box-value" style="color:#16a34a">
                    ${altA !== null ? altA.toFixed(0) : "?"}m / ${altB !== null ? altB.toFixed(0) : "?"}m
                  </span>
                </div>` : nothing}
              ${showUnaccounted ? html`
                <div class="stat-box full-width"
                  style="background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.35)">
                  <span class="stat-box-label">⚠ No data today</span>
                  <span class="stat-box-value" style="color:#d97706">${_formatMinutes(unaccountedMin)}</span>
                  <span class="stat-box-sub">gap since last calculation</span>
                </div>` : nothing}
              ${showSettings ? html`
                <div class="stat-box full-width"
                  style="background:rgba(99,102,241,0.08);border:1px solid rgba(99,102,241,0.25)">
                  <span class="stat-box-label">⚙ Settings</span>
                  <span class="stat-box-value" style="color:#4338ca;font-size:13px;font-family:ui-monospace,monospace;line-height:1.5;white-space:normal;word-break:break-word">
                    <div>proximity ≤ ${settingsAttrs.proximity_threshold_m ?? "?"}m (${settingsAttrs.proximity_zone ?? "?"}) · debounce ${settingsAttrs.debounce_s ?? "?"}s</div>
                    <div style="opacity:0.85">zones ${settingsAttrs.zone_very_near_m ?? "?"}/${settingsAttrs.zone_near_m ?? "?"}/${settingsAttrs.zone_mid_m ?? "?"}/${settingsAttrs.zone_far_m ?? "?"}m</div>
                  </span>
                  <span class="stat-box-sub">proximity threshold · debounce · zones</span>
                </div>` : nothing}
            </div>
          ` : nothing}

        </ha-card>
      `;
    }

  } // end EntityDistanceAvatarCard

  customElements.define("entity-distance-avatar-card", EntityDistanceAvatarCard);

  // ─── editor ──────────────────────────────────────────────────────────────────

  class EntityDistanceAvatarCardEditor extends LitElement {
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
        .hint {
          font-size: 0.75rem;
          color: var(--secondary-text-color);
          margin-top: 3px;
        }
      `;
    }

    setConfig(config) { this._config = config; }

    _update(key, value) {
      if (!this._config) return;
      const cfg = { ...this._config, [key]: value };
      if (value === undefined || value === "") delete cfg[key];
      if (key === "slug") { delete cfg.entity_a; delete cfg.entity_b; } // overrides belong to the old pair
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

    _renderEntitySelect(key, current) {
      if (!this.hass?.states) return html``;
      const entities = Object.keys(this.hass.states)
        .filter(id => id.startsWith("person.") || id.startsWith("device_tracker."))
        .sort();
      return html`
        <select .value=${current} @change=${e => this._select(key, e)}>
          <option value="">— Auto (pair's entity) —</option>
          <option value="none" ?selected=${current === "none"}>— None (show initials) —</option>
          ${entities.map(id => {
            const name = this.hass.states[id]?.attributes?.friendly_name || id;
            return html`<option value=${id} ?selected=${current === id}>${name} (${id})</option>`;
          })}
        </select>`;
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

          <div class="section-title">People</div>
          <div class="row">
            <label>Person A entity (optional)</label>
            ${this._renderEntitySelect("entity_a", this._config.entity_a || "")}
            <div class="hint">Auto uses the pair's own entity; None shows initials.</div>
          </div>
          <div class="row">
            <label>Person B entity (optional)</label>
            ${this._renderEntitySelect("entity_b", this._config.entity_b || "")}
            <div class="hint">Auto uses the pair's own entity; None shows initials.</div>
          </div>

          <div class="section-title">Display</div>
          ${this._checkRow("show_entity_states", "Show entity states (Home / Away / zone)")}
          ${this._checkRow("show_direction", "Show direction (approaching / diverging / stationary)")}
          ${this._checkRow("show_zone", "Show proximity zone label (Very Near … Very Far)")}
          ${this._checkRow("show_proximity_badge", "Show proximity badge (In Proximity / Not in Proximity)")}

          <div class="section-title">Movement</div>
          ${this._checkRow("show_speed", "Show approach speed (km/h)")}
          ${this._checkRow("show_eta", "Show ETA (only when approaching)")}
          ${this._checkRow("show_altitude", "Show altitude (A / delta / B) — requires mobile app GPS")}

          <div class="section-title">Time Together</div>
          ${this._checkRow("show_today_time", "Show time together today")}
          ${this._checkRow("show_proximity_duration", "Show total proximity duration")}
          ${this._checkRow("show_proximity_rate", "Show proximity rate % (duration ÷ time since tracking started)")}
          ${this._checkRow("show_last_seen", "Show last seen together")}
          ${this._checkRow("show_unaccounted_time", "Show data gap warning (time since last calculation)")}
          ${this._checkRow("show_settings", "Show proximity settings summary (proximity threshold · debounce · zones)")}

          <div class="section-title">Layout</div>
          ${this._checkRow("compact", "Compact mode")}

        </div>
      `;
    }
  }

  customElements.define("entity-distance-avatar-card-editor", EntityDistanceAvatarCardEditor);

}); // end whenDefined — load-bearing anchor for tests/frontend harness, do not reword
