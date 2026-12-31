// Logic test for dashboard/strata-monitor-section.js: shims the DOM globals
// the file touches at load time, feeds generate() a fake `hass` backed by the
// real entity/config-entry registry shapes, and asserts the card layout. It
// also drives the section editor through its setConfig/hass lifecycle, to
// assert the DOM is only rebuilt on genuine config changes — HA re-assigns
// `hass` with a fresh object on every state update, and rebuilding on each
// of those would tear down the inputs mid-typing.
// Run: deno run --allow-read dashboard/test-section-strategy.mjs

// The module has no exports; evaluate its source with capturing shims for
// customElements/window so we can reach the registered classes.
globalThis.HTMLElement = class {};
globalThis.document = { createElement: () => ({ setConfig() {} }) };
const src = await Deno.readTextFile(new URL("./strata-monitor-section.js", import.meta.url));
const strategyClass = {};
const win = { customStrategies: [] };
const ce = {
  define(name, cls) { strategyClass[name] = cls; },
  // The editor prefers built-in HA components when the frontend has them;
  // HA 2026.12 does, so the harness exercises that path.
  get: (tag) => (["ha-checkbox", "ha-input", "ha-select"].includes(tag) ? class Fake {} : undefined),
};
new Function("customElements", "window", src)(ce, win);

const Strategy = strategyClass["ll-strategy-section-strata-monitor"];
if (!Strategy) throw new Error("strategy element not defined");

// --- fake hass (synthetic fixtures: documentation-range addresses and
// ULID-shaped entry ids, per the repo's no-real-infrastructure rule) -------
const ENTRY = "01ARZ3NDEKTSV4RRFFQ69G5FA";
const ENTRY2 = "01ARZ3NDEKTSV4RRFFQ69G5FB";
const TITLE1 = "Strata @ 192.0.2.110:8080";
const TITLE2 = "Strata @ 192.0.2.111:8080";
// The first server has every chart source; the second deliberately lacks the
// token counter so the tokens-per-day bar chart must be skipped there.
const registry = [
  { entity_id: "sensor.strata_demo_connection_status", unique_id: `strata_monitor-${ENTRY}-connection`, platform: "strata_monitor", disabled_by: null, original_name: "Connection status", name: null },
  { entity_id: "sensor.strata_demo_model", unique_id: `strata_monitor-${ENTRY}-model`, platform: "strata_monitor", disabled_by: null, original_name: "Model", name: null },
  { entity_id: "sensor.strata_demo_gpu_name", unique_id: `strata_monitor-${ENTRY}-gpu_name`, platform: "strata_monitor", disabled_by: null, original_name: "GPU name", name: null },
  { entity_id: "binary_sensor.strata_demo_model_loaded", unique_id: `strata_monitor-${ENTRY}-model_loaded`, platform: "strata_monitor", disabled_by: null, original_name: "Model loaded", name: null },
  { entity_id: "sensor.strata_demo_total_cost", unique_id: `strata_monitor-${ENTRY}-cost_total`, platform: "strata_monitor", disabled_by: null, original_name: "Total cost", name: null },
  { entity_id: "sensor.strata_demo_cost_per_100k_tokens", unique_id: `strata_monitor-${ENTRY}-cost_per_100k_tokens`, platform: "strata_monitor", disabled_by: null, original_name: "Cost per 100k tokens", name: null },
  { entity_id: "sensor.strata_demo_gpu_cost_total", unique_id: `strata_monitor-${ENTRY}-gpu_cost_total`, platform: "strata_monitor", disabled_by: null, original_name: "GPU electricity cost", name: null },
  { entity_id: "sensor.strata_demo_energy_total", unique_id: `strata_monitor-${ENTRY}-energy_total`, platform: "strata_monitor", disabled_by: null, original_name: "Energy used", name: null },
  { entity_id: "sensor.strata_demo_gpu_power", unique_id: `strata_monitor-${ENTRY}-gpu_power`, platform: "strata_monitor", disabled_by: null, original_name: "GPU power", name: null },
  { entity_id: "sensor.strata_demo_gpu_load", unique_id: `strata_monitor-${ENTRY}-gpu_util`, platform: "strata_monitor", disabled_by: null, original_name: "GPU utilization", name: null },
  { entity_id: "sensor.strata_demo_gpu_temperature", unique_id: `strata_monitor-${ENTRY}-gpu_temp`, platform: "strata_monitor", disabled_by: null, original_name: "GPU temperature", name: null },
  { entity_id: "sensor.strata_demo_vram_used", unique_id: `strata_monitor-${ENTRY}-vram_used`, platform: "strata_monitor", disabled_by: null, original_name: "VRAM used", name: null },
  { entity_id: "sensor.strata_demo_ram_used", unique_id: `strata_monitor-${ENTRY}-ram_used`, platform: "strata_monitor", disabled_by: null, original_name: "RAM used", name: null },
  { entity_id: "sensor.strata_demo_decode_rate", unique_id: `strata_monitor-${ENTRY}-decode_rate`, platform: "strata_monitor", disabled_by: null, original_name: "Decode rate", name: null },
  { entity_id: "sensor.strata_demo_prefill_rate", unique_id: `strata_monitor-${ENTRY}-prefill_rate`, platform: "strata_monitor", disabled_by: null, original_name: "Prefill rate", name: null },
  { entity_id: "sensor.strata_demo_active_requests", unique_id: `strata_monitor-${ENTRY}-active_requests`, platform: "strata_monitor", disabled_by: null, original_name: "Active requests", name: null },
  { entity_id: "sensor.strata_demo_queued_requests", unique_id: `strata_monitor-${ENTRY}-queued_requests`, platform: "strata_monitor", disabled_by: null, original_name: "Queued requests", name: null },
  { entity_id: "sensor.strata_demo_tokens_generated", unique_id: `strata_monitor-${ENTRY}-output_tokens_total`, platform: "strata_monitor", disabled_by: null, original_name: "Tokens generated", name: null },
  // noise that must be ignored:
  { entity_id: "sensor.some_other", unique_id: "other-domain-key", platform: "sensor", disabled_by: null },
  { entity_id: "sensor.strata_demo_disabled", unique_id: `strata_monitor-${ENTRY}-slots_total`, platform: "strata_monitor", disabled_by: "user" },
];
const registry2 = [
  { entity_id: "sensor.strata_mock_gpu_power", unique_id: `strata_monitor-${ENTRY2}-gpu_power`, platform: "strata_monitor", disabled_by: null, original_name: "GPU power", name: null },
  { entity_id: "sensor.strata_mock_decode_rate", unique_id: `strata_monitor-${ENTRY2}-decode_rate`, platform: "strata_monitor", disabled_by: null, original_name: "Decode rate", name: null },
  { entity_id: "sensor.strata_mock_total_cost", unique_id: `strata_monitor-${ENTRY2}-cost_total`, platform: "strata_monitor", disabled_by: null, original_name: "Total cost", name: null },
  // (no output_tokens_total on this server on purpose)
];
const entries = [
  { entry_id: ENTRY, domain: "strata_monitor", title: TITLE1 },
  { entry_id: ENTRY2, domain: "strata_monitor", title: TITLE2 },
  { entry_id: "unrelated", domain: "sensor", title: "Something else" },
];
const hass = {
  async callWS(msg) {
    if (msg.type === "config/entity_registry/list") return [...registry, ...registry2];
    if (msg.type === "config_entries/get") return entries;
    throw new Error(`unexpected WS ${msg.type}`);
  },
};

// --- checks ---------------------------------------------------------------
const section = await Strategy.generate({ type: "custom:strata-monitor" }, hass);
const cards = section.cards;
const tiles = cards.filter((c) => c.type === "tile");
const graphs = cards.filter((c) => c.type === "statistics-graph");

let fails = 0;
const check = (name, ok) => {
  console.log(`${ok ? "PASS" : "FAIL"} ${name}`);
  if (!ok) fails++;
};

check("section is a grid", section.type === "grid");
check("heading first", cards[0].type === "heading" && cards[0].heading === "Strata Monitor");
check("headings are main + both server titles",
  cards[0].heading === "Strata Monitor" &&
  cards.some((c) => c.heading === TITLE1) &&
  cards.some((c) => c.heading === TITLE2));
check("3 headings with 2 servers", cards.filter((c) => c.type === "heading").length === 3);
check("20 tiles (17 first server + 3 second)", tiles.length === 20);
check("tiles carry icon and colour",
  tiles.every((c) => typeof c.icon === "string" && c.icon.startsWith("mdi:") && typeof c.color === "string" && c.color.startsWith("#")));
check("model_loaded renders as a tile",
  tiles.some((c) => c.entity === "binary_sensor.strata_demo_model_loaded"));
check("tiles keep display order",
  tiles[0].entity === "sensor.strata_demo_connection_status");
check("no disabled entity", !cards.some((c) => (c.entity ?? "").includes("disabled")));
check("5 charts (3 first server + 2 second: no token counter)", graphs.length === 5);
check("2 line charts, 5-minute mean, green",
  graphs.filter((c) => c.chart_type === "line").length === 2 &&
  graphs.filter((c) => c.chart_type === "line")
    .every((c) => c.period === "5minute" && JSON.stringify(c.stat_types) === '["mean"]' && c.entities[0].color === "#43a047"));
check("3 bar charts, daily change, blue, ~a month",
  graphs.filter((c) => c.chart_type === "bar").length === 3 &&
  graphs.filter((c) => c.chart_type === "bar")
    .every((c) => c.period === "day" && JSON.stringify(c.stat_types) === '["change"]' && c.days_to_show === 31 && c.entities[0].color === "#1976d2"));
check("tokens/day chart only where the counter exists",
  graphs.some((c) => c.title === "Tokens per day" && c.entities[0].entity === "sensor.strata_demo_tokens_generated") &&
  !graphs.some((c) => c.entities.some((e) => e.entity.startsWith("sensor.strata_mock_") && c.title === "Tokens per day")));
check("one entity per chart, legend hidden",
  graphs.every((c) => c.entities.length === 1 && c.hide_legend === true));
check("registryDependencies entities", Strategy.registryDependencies.includes("entities"));
check("stub config has custom: type", Strategy.getStubConfig().type === "custom:strata-monitor");

// customStrategies registration
check("registered as section strategy", win.customStrategies.some((s) => s.type === "strata-monitor" && s.strategyType === "section"));

// --- server instance selection -------------------------------------------
const oneEntry = await Strategy.generate({ type: "custom:strata-monitor", entries: [ENTRY] }, hass);
check("entries filter keeps only selected server",
  oneEntry.cards.filter((c) => c.type === "tile").length === 17 &&
  oneEntry.cards.filter((c) => c.type === "statistics-graph").length === 3 &&
  !oneEntry.cards.some((c) => c.type === "heading" && c.heading !== "Strata Monitor"));
check("entries filter by title works",
  (await Strategy.generate({ type: "custom:strata-monitor", entries: [TITLE2] }, hass))
    .cards.filter((c) => c.type === "tile").length === 3);
const unknownSel = await Strategy.generate({ type: "custom:strata-monitor", entries: ["nope"] }, hass);
check("unknown selection shows note", unknownSel.cards.some((c) => c.type === "markdown"));
const emptySel = await Strategy.generate({ type: "custom:strata-monitor", entries: [] }, hass);
check("empty entries list means all servers",
  emptySel.cards.filter((c) => c.type === "tile").length === 20);

// history off
const noHist = await Strategy.generate({ type: "custom:strata-monitor", show_history: false }, hass);
check("show_history false drops charts, keeps tiles",
  !noHist.cards.some((c) => c.type === "statistics-graph") &&
  noHist.cards.filter((c) => c.type === "tile").length === 20);

// empty home
const emptyHass = { async callWS(msg) { return msg.type === "config/entity_registry/list" ? [] : []; } };
const empty = await Strategy.generate({ type: "custom:strata-monitor" }, emptyHass);
check("empty home shows markdown note", empty.cards.some((c) => c.type === "markdown"));

// history window: hours map onto whole days for the line chart only
const defWin = section.cards.filter((c) => c.chart_type === "line");
const h48 = await Strategy.generate({ type: "custom:strata-monitor", history_hours: 48 }, hass);
check("default line window is 1 day (24h)", defWin.every((c) => c.days_to_show === 1));
check("history_hours 48 -> line window 2 days, bars stay monthly",
  h48.cards.filter((c) => c.chart_type === "line").every((c) => c.days_to_show === 2) &&
  h48.cards.filter((c) => c.chart_type === "bar").every((c) => c.days_to_show === 31));

// --- title + per-server name overrides ------------------------------------
const titled = await Strategy.generate({ type: "custom:strata-monitor", title: "My LLM farm" }, hass);
check("title overrides main heading and grid title",
  titled.cards[0].heading === "My LLM farm" && titled.title === "My LLM farm");
const blankTitle = await Strategy.generate({ type: "custom:strata-monitor", title: "   " }, hass);
check("blank title falls back to default", blankTitle.cards[0].heading === "Strata Monitor");
const named = await Strategy.generate({
  type: "custom:strata-monitor",
  entries: [{ entry: ENTRY, name: "Unicorn" }, ENTRY2],
}, hass);
check("object entry name overrides server heading",
  named.cards.some((c) => c.type === "heading" && c.heading === "Unicorn") &&
  named.cards.some((c) => c.type === "heading" && c.heading === TITLE2) &&
  !named.cards.some((c) => c.type === "heading" && c.heading === TITLE1));
const namedByTitle = await Strategy.generate({
  type: "custom:strata-monitor",
  entries: [{ entry: TITLE2, name: "Sandbox" }],
}, hass);
check("object entry matches by title and applies name",
  namedByTitle.cards.some((c) => c.type === "heading" && c.heading === "Sandbox") &&
  namedByTitle.cards.filter((c) => c.type === "tile").length === 3);
const namedEmpty = await Strategy.generate({
  type: "custom:strata-monitor", title: "Farm",
  entries: [{ entry: ENTRY, name: "" }, ENTRY2],
}, hass);
check("empty name override falls back to entry title",
  namedEmpty.cards[0].heading === "Farm" &&
  namedEmpty.cards.some((c) => c.type === "heading" && c.heading === TITLE1));

// --- editor: focus-safe DOM lifecycle --------------------------------------
const Editor = strategyClass["strata-monitor-section-editor"];
if (!Editor) throw new Error("editor element not defined");

// Tiny fake DOM: the editor only queries a fixed set of ids / data-* hooks,
// so a node list plus a mini selector matcher is enough. Each node records
// its listeners so tests can "fire" user events at it.
const mkNode = (props) => {
  const handlers = {};
  return {
    ...props,
    addEventListener(type, fn) {
      (handlers[type] ??= []).push(fn);
    },
    emit(type, detail = {}) {
      for (const fn of handlers[type] ?? []) fn({ detail });
    },
  };
};
const matchNodes = (sel, nodes) => {
  const out = [];
  for (const part of sel.split(",")) {
    const s = part.trim();
    for (const n of nodes) {
      const idMatch = /^#(.+)$/.exec(s);
      const nameMatch = /^\[data-name="(.+)"\]$/.exec(s);
      const hit = idMatch
        ? n.id === idMatch[1]
        : s === "[data-entry]"
          ? n.dataset?.entry !== undefined
          : s === "[data-name]"
            ? n.dataset?.name !== undefined
            : nameMatch
              ? n.dataset?.name === nameMatch[1]
              : false;
      if (hit && !out.includes(n)) out.push(n);
    }
  }
  return out;
};
const editorHass = {
  async callWS(msg) {
    if (msg.type === "config_entries/get") return entries;
    throw new Error(`unexpected WS ${msg.type}`);
  },
};
const mkEditor = () => {
  const nodes = [
    mkNode({ id: "section-title", tagName: "HA-INPUT", dataset: { value: "", placeholder: "Strata Monitor" }, value: "", placeholder: "" }),
    mkNode({ id: "show-history", tagName: "HA-CHECKBOX", dataset: { checked: "1" }, checked: true }),
    mkNode({ id: "hours-select", tagName: "HA-SELECT", options: [], value: 24 }),
    ...entries.filter((e) => e.domain === "strata_monitor").map((e) =>
      mkNode({ id: `entry-${e.entry_id}`, tagName: "HA-CHECKBOX", dataset: { entry: e.entry_id, checked: "1" }, checked: true })
    ),
    ...entries.filter((e) => e.domain === "strata_monitor").map((e) =>
      mkNode({ id: `name-${e.entry_id}`, tagName: "HA-INPUT", dataset: { name: e.entry_id }, value: "", placeholder: e.title })
    ),
  ];
  const editor = new Editor();
  const stats = { rebuilds: 0, events: [] };
  // Counting innerHTML assignments counts actual DOM builds — the thing
  // that steals focus when it happens on every hass update.
  Object.defineProperty(editor, "innerHTML", {
    configurable: true,
    set(html) { stats.rebuilds++; },
    get() { return ""; },
  });
  editor.querySelector = (sel) => matchNodes(sel, nodes)[0] ?? null;
  editor.querySelectorAll = (sel) => matchNodes(sel, nodes);
  editor.dispatchEvent = (ev) => stats.events.push(ev);
  return { editor, stats };
};
// _render awaits callWS, so drain the microtask queue after each step.
const flush = async () => {
  for (let i = 0; i < 12; i++) await null;
};

const { editor: ed, stats } = mkEditor();
ed.setConfig({ type: "custom:strata-monitor" });
await flush();
check("setConfig without hass does not build the DOM", stats.rebuilds === 0);
ed.hass = editorHass;
await flush();
check("first config+hass pair builds the DOM exactly once", stats.rebuilds === 1);
// The bug this guards against: HA assigns a fresh hass object every few
// seconds; each assignment used to tear down the whole editor DOM.
for (let i = 0; i < 3; i++) {
  ed.hass = { async callWS(msg) { return msg.type === "config_entries/get" ? entries : []; } };
  await flush();
}
check("fresh hass objects do not rebuild the DOM (focus safety)", stats.rebuilds === 1);
ed.setConfig({ type: "custom:strata-monitor" });
await flush();
check("HA echoing the same config back does not rebuild", stats.rebuilds === 1);
ed.setConfig({ type: "custom:strata-monitor", title: "Farm" });
await flush();
check("a genuine config change does rebuild", stats.rebuilds === 2);

// hass arrives while a render triggered by setConfig is still in flight
// (same tick): the in-flight guard must keep it to exactly one build.
const { editor: ed2, stats: stats2 } = mkEditor();
ed2.hass = editorHass; // no config yet: nothing to build
ed2.setConfig({ type: "custom:strata-monitor" }); // render starts (awaits callWS)
ed2.hass = { async callWS() { return []; } }; // same tick: fresh hass while rendering
await flush();
check("config+hass arriving together builds the DOM exactly once", stats2.rebuilds === 1);

// User edits fire config-changed; HA's echo of that config must not rebuild.
const titleNode = ed.querySelector("#section-title");
titleNode.value = "RTX farm";
titleNode.emit("input");
await flush();
const fired = stats.events.at(-1);
check("typing in the title fires config-changed",
  fired?.type === "config-changed" && fired.detail.config.title === "RTX farm");
ed.setConfig(fired.detail.config);
await flush();
check("HA echoing the fired config back does not rebuild", stats.rebuilds === 2);

// Unchecking a server narrows the fired entries list.
const box2 = ed.querySelector(`#entry-${ENTRY2}`);
box2.checked = false;
box2.emit("change");
await flush();
const fired2 = stats.events.at(-1);
check("unchecking a server narrows the fired entries",
  Array.isArray(fired2.detail.config.entries) &&
  fired2.detail.config.entries.length === 1 &&
  fired2.detail.config.entries[0] === ENTRY);

// The hours dropdown fires on `selected` and carries the new value.
const sel = ed.querySelector("#hours-select");
sel.emit("selected", { value: 48 });
await flush();
check("changing the hours preset fires config-changed",
  stats.events.at(-1).detail.config.history_hours === 48);

console.log(fails === 0 ? "ALL PASS" : `${fails} FAILURES`);
Deno.exit(fails === 0 ? 0 : 1);