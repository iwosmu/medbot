// Automated exploration card in /panel (issue #30 + #32): starts/stops/resets
// nav.explore.Mission on the unified closed space, shows live LiDAR-seen vs
// camera-searched progress, people found, and downloads the JSON report.

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { num } from "./words.js";

const PHASES = {
  idle: "Ready",
  explore: "Exploring",
  return: "Returning home",
  done: "Complete",
  stopped: "Stopped",
};

export function createExplore() {
  const status = h("p", { class: "mode", text: "Ready" });
  const detail = h("p", { class: "reading__more", text: "Maps unknown floor (4 m LiDAR, 3 m camera) on this space." });
  const metrics = h("p", { class: "reading__more sim-metrics", text: "" });
  const fill = h("i");
  const bar = h("div", { class: "bar", role: "progressbar", "aria-label": "Exploration progress", hidden: true }, fill);

  const strategy = h("select", { class: "sim-select", "aria-label": "Exploration strategy" },
    h("option", { value: "gain", text: "Gain / sec" }),
    h("option", { value: "nearest", text: "Nearest first" }));
  const budget = h("select", { class: "sim-select", "aria-label": "Time budget" },
    h("option", { value: "60", text: "60 s" }),
    h("option", { value: "180", text: "180 s" }),
    h("option", { value: "300", text: "300 s", selected: true }),
    h("option", { value: "600", text: "600 s" }));
  const stopOnFind = h("input", { type: "checkbox", checked: true });
  const showPeople = h("input", { type: "checkbox", checked: false, onchange: () => api.setLayer("hiddenPeople", showPeople.checked) });

  const goBtn = h("button", {
    class: "button button--go",
    type: "button",
    text: "Start exploration",
    onclick: () => api.startExplore({
      strategy: strategy.value,
      budget_s: Number(budget.value),
      return_when_found: stopOnFind.checked,
    }),
  });
  const stopBtn = h("button", { class: "button", type: "button", text: "Stop", hidden: true, onclick: () => api.stopExplore() });
  const resetBtn = h("button", { class: "button", type: "button", text: "Reset", hidden: true, onclick: () => api.resetExplore() });
  const reportLink = h("a", { class: "link", href: "/api/twin/explore/report", download: "explore-report.json", text: "Report JSON", hidden: true });

  const legend = h("p", { class: "sim-legend" },
    h("span", { class: "sim-dot sim-dot--unknown" }), "Unseen ",
    h("span", { class: "sim-dot sim-dot--seen" }), "LiDAR ",
    h("span", { class: "sim-dot sim-dot--searched" }), "Camera ",
    h("span", { class: "sim-dot sim-dot--frontier" }), "Frontier");

  const card = h("section", { class: "readings sim-card", "aria-label": "Automated exploration" },
    h("div", { class: "reading" },
      h("p", { class: "reading__name" }, "Automated exploration", h("span", { class: "mark", text: "simulated" })),
      status,
      detail,
      metrics,
      bar,
      h("div", { class: "sim-row" }, strategy, budget),
      h("div", { class: "sim-checks" },
        h("label", { class: "sim-check" }, stopOnFind, " Return on first person"),
        h("label", { class: "sim-check" }, showPeople, " Show hidden people")),
      h("div", { class: "sim-actions" }, goBtn, stopBtn, resetBtn, reportLink),
      legend));

  function show() {
    card.hidden = isReal() || !state.map;
    if (card.hidden) return;
    showPeople.checked = !!state.layers.hiddenPeople;
    const e = state.explore;
    if (!e || (e.phase === "idle" && !e.grid)) {
      put(status, "Ready");
      put(detail, e && e.people_total ? `Space has ${e.people_total} hidden people to find.` : "Starts from unknown and maps the closed floor.");
      put(metrics, "");
      bar.hidden = true;
      goBtn.hidden = false;
      goBtn.disabled = !state.online;
      stopBtn.hidden = true;
      resetBtn.hidden = true;
      reportLink.hidden = true;
      return;
    }
    put(status, PHASES[e.phase] || e.phase);
    const why = e.reason ? ` · ${e.reason}` : "";
    // Simulated people found in a simulated walk: shown here only, never pinned as incidents (the mission's record).
    const names = e.found.length ? ": " + e.found.map((p) => p.name).join(", ") : "";
    put(detail, `Simulated finds ${e.found.length}/${e.people_total}${names} (not incidents)${why}`);
    put(metrics, `Seen ${num(e.seen_m2, 1)} m² · Checked ${num(e.searched_m2, 1)} m² · Walked ${num(e.walked_m, 1)} m · ${num(e.time_s, 0)}/${num(e.budget_s, 0)} s`);
    const pct = e.budget_s > 0 ? Math.min(100, Math.round((e.time_s / e.budget_s) * 100)) : 0;
    bar.hidden = false;
    fill.style.width = pct + "%";
    goBtn.hidden = !!e.active;
    goBtn.disabled = !state.online;
    stopBtn.hidden = !e.active;
    resetBtn.hidden = !!e.active;
    reportLink.hidden = !e.grid;
  }

  on("explore", show);
  on("map", show);
  on("online", show);
  on("layers", show);
  on("odom", show);
  on("walk", show);
  show();
  return card;
}
