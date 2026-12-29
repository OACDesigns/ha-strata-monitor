// Logic test for dashboard/strata-monitor-section.js: shims the DOM globals
// the file touches at load time, feeds generate() a fake `hass` backed by the
// real entity/config-entry registry shapes, and asserts the card layout.
// Run: deno run --allow-read dashboard/test-section-strategy.mjs

// The module has no exports; evaluate its source with capturing shims for
// customElements/window so we can reach the registered classes.
globalThis.HTMLElement = class {};
globalThis.document = { createElement: () => ({ setConfig() {} }) };
const src = await Deno.readTextFile(new URL("./strata-monitor-section.js", import.meta.url));
const strategyClass = {};
const win = { customStrategies: [] };
const ce = { define(name, cls) { strategyClass[name] = cls; } };
new Function("customElements", "window", src)(ce, win);

const Strategy = strategyClass["ll-strategy-section-strata-monitor"];
if (!Strategy) throw new Error("strategy element not defined");

// --- fake hass (synthetic fixtures: documentation-range addresses and
// ULID-shaped entry ids, per the repo's no-real-infrastructure rule) -------
const ENTRY = "01ARZ3NDEKTSV4RRFFQ69G5FA";
const ENTRY2 = "01ARZ3NDEKTSV4RRFFQ69G5FB";
const TITLE1 = "Strata @ 192.0.2.110:8080";
const TITLE2 = "Strata @ 192.0.2.111:8080";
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
  // noise that must be ignored:
  { entity_id: "sensor.some_other", unique_id: "other-domain-key", platform: "sensor", disabled_by: null },
  { entity_id: "sensor.strata_demo_disabled", unique_id: `strata_monitor-${ENTRY}-slots_total`, platform: "strata_monitor", disabled_by: "user" },
];
const registry2 = [
  { entity_id: "sensor.strata_mock_gpu_power", unique_id: `strata_monitor-${ENTRY2}-gpu_power`, platform: "strata_monitor", disabled_by: null, original_name: "GPU power", name: null },
  { entity_id: "sensor.strata_mock_decode_rate", unique_id: `strata_monitor-${ENTRY2}-decode_rate`, platform: "strata_monitor", disabled_by: null, original_name: "Decode rate", name: null },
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
check("19 value cards (17 + 2 from second server)", cards.filter((c) => c.type === "sensor" || c.type === "entity").length === 19);
check("model_loaded uses entity card", cards.some((c) => c.type === "entity" && c.entity === "binary_sensor.strata_demo_model_loaded"));
check("no disabled entity", !cards.some((c) => (c.entity ?? "").includes("disabled")));
check("6 history graphs", cards.filter((c) => c.type === "history-graph").length === 6);
check("per-entry headings with 2 servers", cards.filter((c) => c.type === "heading").length === 3);
check("graphs use 24h default", cards.filter((c) => c.type === "history-graph").every((c) => c.hours_to_show === 24));
check("registryDependencies entities", Strategy.registryDependencies.includes("entities"));
check("stub config has custom: type", Strategy.getStubConfig().type === "custom:strata-monitor");

// customStrategies registration
check("registered as section strategy", win.customStrategies.some((s) => s.type === "strata-monitor" && s.strategyType === "section"));

// --- server instance selection -------------------------------------------
const oneEntry = await Strategy.generate({ type: "custom:strata-monitor", entries: [ENTRY] }, hass);
check("entries filter keeps only selected server",
  oneEntry.cards.filter((c) => c.type === "sensor" || c.type === "entity").length === 17 &&
  !oneEntry.cards.some((c) => c.type === "heading" && c.heading !== "Strata Monitor"));
check("entries filter by title works",
  (await Strategy.generate({ type: "custom:strata-monitor", entries: [TITLE2] }, hass))
    .cards.filter((c) => c.type === "sensor" || c.type === "entity").length === 2);
check("graphs respect entries filter",
  oneEntry.cards.filter((c) => c.type === "history-graph")
    .every((c) => c.entities.length === c.entities.filter((e) => e.startsWith("sensor.strata_demo_") || e.startsWith("binary_sensor.strata_demo_")).length));
const unknownSel = await Strategy.generate({ type: "custom:strata-monitor", entries: ["nope"] }, hass);
check("unknown selection shows note", unknownSel.cards.some((c) => c.type === "markdown"));
const emptySel = await Strategy.generate({ type: "custom:strata-monitor", entries: [] }, hass);
check("empty entries list means all servers",
  emptySel.cards.filter((c) => c.type === "sensor" || c.type === "entity").length === 19);

// history off
const noHist = await Strategy.generate({ type: "custom:strata-monitor", show_history: false }, hass);
check("show_history false drops graphs", !noHist.cards.some((c) => c.type === "history-graph"));

// empty home
const emptyHass = { async callWS(msg) { return msg.type === "config/entity_registry/list" ? [] : []; } };
const empty = await Strategy.generate({ type: "custom:strata-monitor" }, emptyHass);
check("empty home shows markdown note", empty.cards.some((c) => c.type === "markdown"));

// custom hours
const h48 = await Strategy.generate({ type: "custom:strata-monitor", history_hours: 48 }, hass);
check("history_hours honoured", h48.cards.filter((c) => c.type === "history-graph").every((c) => c.hours_to_show === 48));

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
  namedByTitle.cards.filter((c) => c.type === "sensor" || c.type === "entity").length === 2);
const namedEmpty = await Strategy.generate({
  type: "custom:strata-monitor", title: "Farm",
  entries: [{ entry: ENTRY, name: "" }, ENTRY2],
}, hass);
check("empty name override falls back to entry title",
  namedEmpty.cards[0].heading === "Farm" &&
  namedEmpty.cards.some((c) => c.type === "heading" && c.heading === TITLE1));

console.log(fails === 0 ? "ALL PASS" : `${fails} FAILURES`);
Deno.exit(fails === 0 ? 0 : 1);