/**
 * Strata Monitor — Lovelace "Automatic section" strategy.
 *
 * Generates ONE grid section for every configured Strata server: colourful
 * `tile` cards for the at-a-glance statistics, plus three
 * `statistics-graph` cards — a decode-rate line chart and tokens-per-day
 * and cost-per-day bar charts over the current month. Entities are
 * discovered from the entity registry (platform == strata_monitor), so
 * the section works for any number of servers without hand-wiring ids.
 *
 * Install: copy this file to <config>/www/community/strata-monitor/,
 * add it as a Lovelace resource (module), then in a sections view create
 * a section and pick "Strata Monitor" under Community sections.
 *
 * Options (all optional):
 *   title          (str)   section title / main heading; default
 *                          "Strata Monitor"
 *   entries        (list)  which Strata server instances to include; each
 *                          item is a config entry id, an entry title, or
 *                          { entry, name } where name overrides the
 *                          per-server heading; absent means all servers
 *   show_history   (bool,  default true)  include the charts
 *   history_hours  (int,   default 24)    window of the decode-rate line
 *                          chart; the bar charts always cover ~a month
 */

const DOMAIN = "strata_monitor";
const TYPE = "strata-monitor";

/** Chart series colours: green lines, blue bars. */
const LINE_COLOR = "#43a047";
const BAR_COLOR = "#1976d2";
/** The per-day bar charts cover roughly the current month. */
const MONTH_DAYS = 31;

/**
 * Statistics shown as colourful `tile` cards, in display order. Each entry
 * carries a concise icon and colour: green for healthy / throughput,
 * purple for identity, orange for money, amber for hardware load, red for
 * heat, teal for memory, blue for the request queue.
 */
const TILES = [
  { key: "connection", icon: "mdi:check-network-outline", color: "#43a047" },
  { key: "model", icon: "mdi:brain", color: "#7e57c2" },
  { key: "gpu_name", icon: "mdi:expansion-card", color: "#7e57c2" },
  { key: "model_loaded", icon: "mdi:check-circle", color: "#43a047" }, // binary sensor
  { key: "cost_total", icon: "mdi:cash-multiple", color: "#f57c00" },
  { key: "cost_per_100k_tokens", icon: "mdi:tag", color: "#f57c00" },
  { key: "gpu_cost_total", icon: "mdi:cash", color: "#f57c00" },
  { key: "energy_total", icon: "mdi:leaf", color: "#43a047" },
  { key: "gpu_power", icon: "mdi:flash", color: "#ffb300" },
  { key: "gpu_util", icon: "mdi:gauge", color: "#ffb300" },
  { key: "gpu_temp", icon: "mdi:thermometer", color: "#e53935" },
  { key: "vram_used", icon: "mdi:memory", color: "#26a69a" },
  { key: "ram_used", icon: "mdi:chip", color: "#26a69a" },
  { key: "decode_rate", icon: "mdi:speedometer", color: "#43a047" },
  { key: "prefill_rate", icon: "mdi:speedometer-medium", color: "#43a047" },
  { key: "active_requests", icon: "mdi:counter", color: "#42a5f5" },
  { key: "queued_requests", icon: "mdi:tray-full", color: "#42a5f5" },
];

/**
 * History charts, one set per server. `windowed` charts follow the
 * history_hours option; the day bars are pinned to ~a month. The rate and
 * monetary sensors carry their own units, so no `unit` is set here and the
 * card falls back to each entity's metadata unit.
 */
const CHARTS = [
  {
    key: "decode_rate",
    title: "Decode rate",
    chart_type: "line",
    period: "5minute",
    stat_types: ["mean"],
    color: LINE_COLOR,
    windowed: true,
  },
  {
    key: "output_tokens_total",
    title: "Tokens per day",
    chart_type: "bar",
    period: "day",
    stat_types: ["change"],
    color: BAR_COLOR,
  },
  {
    key: "cost_total",
    title: "Cost per day",
    chart_type: "bar",
    period: "day",
    stat_types: ["change"],
    color: BAR_COLOR,
  },
];

class StrataMonitorSectionStrategy extends HTMLElement {
  // Rebuild when the entity registry changes (a new Strata server entry
  // shows up without a reload).
  static registryDependencies = ["entities"];

  static getStubConfig() {
    return { type: `custom:${TYPE}` };
  }

  static getConfigElement() {
    return document.createElement("strata-monitor-section-editor");
  }

  static async generate(config, hass) {
    const showHistory = config.show_history !== false;
    const hours = config.history_hours || 24;
    // statistics-graph windows are day-based: map the hours option onto
    // whole days (24h -> 1 day).
    const lineDays = Math.max(1, Math.ceil(hours / 24));
    const title = (config.title || "").trim() || "Strata Monitor";
    // Optional allow-list of server instances: entry ids, entry titles, or
    // { entry, name } objects (name overrides the per-server heading).
    // Absent (or empty) means "every configured server".
    const wanted = Array.isArray(config.entries) && config.entries.length > 0
      ? config.entries.map((e) =>
          e && typeof e === "object" && typeof e.entry === "string"
            ? { entry: String(e.entry), name: typeof e.name === "string" ? String(e.name) : null }
            : String(e)
        )
      : null;

    const [registry, entries] = await Promise.all([
      hass.callWS({ type: "config/entity_registry/list" }),
      hass.callWS({ type: "config_entries/get" }),
    ]);

    const strataEntries = entries.filter((e) => e.domain === DOMAIN);
    const selected = wanted
      ? strataEntries.filter((e) => wanted.some((w) =>
          typeof w === "string"
            ? w === e.entry_id || w === e.title
            : w.entry === e.entry_id || w.entry === e.title
        ))
      : strataEntries;
    const selectedIds = new Set(selected.map((e) => e.entry_id));
    const titles = {};
    const names = {};
    for (const entry of selected) {
      titles[entry.entry_id] = entry.title;
      const override = wanted?.find((w) =>
        typeof w === "object" && (w.entry === entry.entry_id || w.entry === entry.title)
      );
      if (override?.name) names[entry.entry_id] = override.name;
    }

    // entry_id -> sensor key -> { entity_id, name }
    const byEntry = {};
    const keys = new Set([...TILES.map((t) => t.key), ...CHARTS.map((c) => c.key)]);
    for (const reg of registry) {
      if (reg.platform !== DOMAIN || reg.disabled_by) continue;
      const uid = reg.unique_id;
      if (!uid || !uid.startsWith(`${DOMAIN}-`)) continue;
      const rest = uid.slice(DOMAIN.length + 1);
      const dash = rest.indexOf("-");
      if (dash < 0) continue;
      const entryId = rest.slice(0, dash);
      if (!selectedIds.has(entryId)) continue;
      const key = rest.slice(dash + 1);
      if (!keys.has(key)) continue;
      (byEntry[entryId] ||= {})[key] = { entity_id: reg.entity_id, name: reg.name || reg.original_name };
    }

    const entryIds = Object.keys(byEntry);
    const cards = [{ type: "heading", heading: title }];

    if (entryIds.length === 0) {
      cards.push({
        type: "markdown",
        content:
          strataEntries.length === 0
            ? "_No Strata Monitor servers configured._"
            : "_None of the selected Strata server instances have entities yet._",
        });
      return { type: "grid", title, cards };
    }

    const multi = entryIds.length > 1;
    for (const entryId of entryIds.sort((a, b) =>
      (names[a] || titles[a] || a).localeCompare(names[b] || titles[b] || b)
    )) {
      const found = byEntry[entryId];
      // A server heading is redundant when it matches the section title and
      // only one server is shown — except when the user gave it a name.
      if (multi || names[entryId]) {
        cards.push({ type: "heading", heading: names[entryId] || titles[entryId] || entryId });
      }
      for (const tile of TILES) {
        const ent = found[tile.key];
        if (!ent) continue;
        cards.push({
          type: "tile",
          entity: ent.entity_id,
          name: ent.name,
          icon: tile.icon,
          color: tile.color,
        });
      }
      if (showHistory) {
        for (const chart of CHARTS) {
          const ent = found[chart.key];
          if (!ent) continue; // a missing counter simply skips its chart
          cards.push({
            type: "statistics-graph",
            title: chart.title,
            entities: [{ entity: ent.entity_id, color: chart.color }],
            chart_type: chart.chart_type,
            period: chart.period,
            stat_types: chart.stat_types,
            days_to_show: chart.windowed ? lineDays : MONTH_DAYS,
            hide_legend: true,
          });
        }
      }
    }

    return { type: "grid", title, cards };
  }
}
/** Dropdown presets for the history window (hours). */
const HOUR_PRESETS = [6, 12, 24, 48, 72, 168];

/** Normalise a section config to the fixed shape the editor renders from.
 *  Both setConfig() and fire() run through here so they produce
 *  byte-identical JSON — that is what lets setConfig() recognise HA's echo
 *  of a config it just received and skip rebuilding the DOM. */
const normalizeConfig = (config) => ({
  type: config.type,
  title: typeof config.title === "string" ? config.title : "",
  entries: Array.isArray(config.entries) ? [...config.entries] : undefined,
  show_history: config.show_history !== false,
  history_hours: config.history_hours || 24,
});

class StrataMonitorSectionEditor extends HTMLElement {
  setConfig(config) {
    const next = normalizeConfig(config);
    // HA can re-send the config we already show; rebuilding the DOM on
    // every setConfig would drop focus from a text field mid-typing.
    if (JSON.stringify(next) !== JSON.stringify(this._config)) {
      this._config = next;
      this._render();
    }
  }

  // HA hands out a fresh `hass` object on every state update — it does not
  // reuse one — so "same object" cannot mean "nothing changed". `hass` is
  // only used for the one-time registry lookup in _render(); rebuilding the
  // DOM on every assignment would tear down the inputs mid-typing and
  // steal focus. The DOM is built once, when both config and hass are
  // present, and rebuilt only when the config genuinely changes.
  set hass(hass) {
    const fresh = this._hass !== hass;
    this._hass = hass;
    if (fresh && this._config && !this._rendered && !this._rendering) this._render();
  }

  get hass() {
    return this._hass;
  }

  async _render() {
    if (!this._config || !this._hass || this._rendering) return;
    this._rendering = true;
    const config = this._config;
    let strataEntries = [];
    try {
      const entries = await this._hass.callWS({ type: "config_entries/get" });
      strataEntries = entries.filter((e) => e.domain === DOMAIN);
    } catch {
      // No registry access (e.g. preview): fall back to the plain options.
      strataEntries = [];
    }

    const selected = new Set();
    const nameOverrides = {};
    for (const e of config.entries ?? []) {
      if (e && typeof e === "object") {
        selected.add(String(e.entry));
        if (typeof e.name === "string" && e.name) nameOverrides[String(e.entry)] = e.name;
      } else {
        selected.add(String(e));
      }
    }
    const allSelected = !config.entries; // no allow-list -> every server

    const hours = Number(config.history_hours) || 24;
    const hourOptions = (HOUR_PRESETS.includes(hours) ? HOUR_PRESETS : [...HOUR_PRESETS, hours].sort((a, b) => a - b))
      .map((v) => ({ label: `${v} ${v === 1 ? "hour" : "hours"}`, value: v }));

    // Built-in HA components when available, styled native controls
    // otherwise (older frontends without ha-input / ha-select). Both
    // variants carry the same data-* hooks, so the wiring below and the
    // serializer in fire() work identically for either.
    const has = (tag) => !!customElements.get(tag);
    const checkbox = (id, dataEntry, checked, label) =>
      has("ha-checkbox")
        ? `<ha-checkbox id="${id}"${dataEntry ? ` data-entry="${dataEntry}"` : ""} data-checked="${checked ? "1" : "0"}">${escapeHtml(label)}</ha-checkbox>`
        : `<label class="sm-labeled"><input type="checkbox" id="${id}"${dataEntry ? ` data-entry="${dataEntry}"` : ""} class="sm-native-cb" ${checked ? "checked" : ""} /><span>${escapeHtml(label)}</span></label>`;
    const textInput = (id, value, placeholder, width, dataName = "") =>
      has("ha-input")
        ? `<ha-input id="${id}"${dataName ? ` data-name="${dataName}"` : ""} data-value="${escapeHtml(value)}" data-placeholder="${escapeHtml(placeholder)}" style="width:${width}"></ha-input>`
        : `<input type="text" id="${id}"${dataName ? ` data-name="${dataName}"` : ""} class="sm-native-input" value="${escapeHtml(value)}" placeholder="${escapeHtml(placeholder)}" style="width:${width}" aria-label="${escapeHtml(placeholder)}" />`;

    const rows = strataEntries
      .map(
        (e) => `<div class="sm-row">
          ${checkbox(`entry-${e.entry_id}`, e.entry_id, selected.has(e.entry_id) || allSelected, e.title)}
          ${textInput(`name-${e.entry_id}`, nameOverrides[e.entry_id] ?? "", e.title, "12em", e.entry_id)}
        </div>`
      )
      .join("");

    this.innerHTML = `
      <style>
        .sm-stack { display: flex; flex-direction: column; gap: 12px; }
        .sm-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
        .sm-label { color: var(--secondary-text-color); font-size: 0.95em; }
        .sm-head { font-weight: 500; }
        .sm-hint { color: var(--secondary-text-color); font-size: 0.85em; }
        .sm-labeled { display: flex; align-items: center; gap: 8px; }
        .sm-native-input {
          background: var(--input-fill-color, var(--card-background-color, #ffffff));
          border: 1px solid var(--input-stroke-color, var(--divider-color, #c8c8c8));
          border-radius: 6px;
          color: var(--primary-text-color, #23262b);
          padding: 0 10px;
          height: 2.5em;
          font: inherit;
        }
        .sm-native-cb { accent-color: var(--accent-color, var(--primary-color)); width: 1.15em; height: 1.15em; }
        ha-select { width: 10em; }
      </style>
      <div class="sm-stack">
        <div class="sm-row">
          <span class="sm-label">Section title</span>
          ${textInput("section-title", config.title, "Strata Monitor", "14em")}
        </div>
        ${strataEntries.length
          ? `<div class="sm-stack">
              <div class="sm-head">Servers</div>
              <div class="sm-hint">Tick the servers to include; a display name replaces the heading shown for that server.</div>
              ${rows}
            </div>`
          : ""}
        <div class="sm-row">
          ${checkbox("show-history", "", config.show_history, "Show history charts")}
        </div>
        <div class="sm-stack">
          <div class="sm-row">
            <span class="sm-label">Hours of history</span>
            ${has("ha-select")
              ? `<ha-select id="hours-select"></ha-select>`
              : `<input type="number" id="hours-native" class="sm-native-input" min="1" max="8760" value="${hours}" style="width:6em" aria-label="Hours of history" />`}
          </div>
          <div class="sm-hint">Sets the decode-rate chart's window; the tokens-per-day and cost-per-day bar charts always cover about a month.</div>
        </div>
      </div>`;

    const fire = () => {
      const out = { type: config.type };
      const title = (this.querySelector("#section-title")?.value ?? "").trim();
      if (title && title !== "Strata Monitor") out.title = title;
      out.show_history = !!(this.querySelector("#show-history")?.checked);
      const hoursEl = this.querySelector("#hours-select");
      out.history_hours =
        hoursEl?.tagName === "HA-SELECT" ? this._hours : Number(this.querySelector("#hours-native")?.value) || 24;
      const boxes = [...this.querySelectorAll("[data-entry]")];
      const checked = boxes.filter((b) => b.checked).map((b) => b.dataset.entry);
      // All servers checked (or none configured) -> leave `entries` unset.
      // Keep `entries` when any server has a name override (all-checked
      // still needs it to carry the { entry, name } objects).
      const named = checked.some((id) => (this.querySelector(`[data-name="${id}"]`)?.value ?? "").trim());
      if (boxes.length && (checked.length !== boxes.length || named)) {
        out.entries = checked.map((id) => {
          const name = (this.querySelector(`[data-name="${id}"]`)?.value ?? "").trim();
          return name ? { entry: id, name } : id;
        });
      }
      // Remember what we fired, normalised, so that when HA echoes this
      // config back through setConfig() the guard there matches and skips
      // the DOM rebuild — that rebuild is what was stealing focus from the
      // field being typed into. The preview still updates (HA re-fires
      // config-changed upward); only the editor's own DOM stays put.
      this._config = normalizeConfig(out);
      this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: out } }));
    };

    // Built-in components take their state via properties, not attributes —
    // apply it here, then listen for changes.
    this._hours = hours;
    for (const el of this.querySelectorAll("[data-entry], #show-history")) {
      if (el.tagName === "HA-CHECKBOX") el.checked = el.dataset.checked === "1";
      el.addEventListener("change", fire);
    }
    for (const el of this.querySelectorAll("#section-title, [data-name]")) {
      if (el.tagName === "HA-INPUT") {
        el.value = el.dataset.value;
        el.placeholder = el.dataset.placeholder;
      }
      el.addEventListener("input", fire);
      el.addEventListener("change", fire);
    }
    const sel = this.querySelector("#hours-select");
    if (sel) {
      sel.options = hourOptions;
      sel.value = hours;
      sel.addEventListener("selected", (e) => {
        this._hours = e.detail?.value ?? this._hours;
        fire();
      });
    } else {
      this.querySelector("#hours-native")?.addEventListener("change", fire);
    }

    // The DOM is in place: later hass assignments (fresh object, every
    // state update) must not tear it down again.
    this._rendered = true;
    this._rendering = false;
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

customElements.define("ll-strategy-section-strata-monitor", StrataMonitorSectionStrategy);
customElements.define("strata-monitor-section-editor", StrataMonitorSectionEditor);

// Offer it in the dashboard editor under Community sections.
window.customStrategies = window.customStrategies || [];
window.customStrategies.push({
  type: TYPE,
  strategyType: "section",
  name: "Strata Monitor",
  description:
    "Colourful tiles for the live statistics plus history charts — decode rate, tokens per day, cost per day — for your Strata servers, in one section.",
  documentationURL: "https://github.com/OACDesigns/ha-strata-monitor",
});