// Simulated link-loss & walk-back-in-legs card in /panel (issues #11, #14):
// models onboard/medbot_watchdog.py's slow walk-back (0.15 m/s, 1 m legs, 5 s
// listens) inside the 3D space so link-loss recovery can be visualised and
// triggered anywhere on the map.

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { num } from "./words.js";

function labelOf(r) {
  if (!r || r.state === "drive") return r && r.enabled ? "Armed · link up" : "Off (stop only)";
  if (r.state === "pause") return `Link lost · pause (${num(r.countdown_s, 1)} s)`;
  if (r.state === "back") return `Walking back · leg ${r.leg}`;
  if (r.state === "listen") return `Listening after leg ${r.leg} (${num(r.countdown_s, 1)} s)`;
  if (r.state === "wait") return "Walked back · waits for answer";
  if (r.state === "probe") return `Looking for connection (${num(r.countdown_s, 1)} s)`;
  return r.state;
}

export function createRecovery() {
  const status = h("p", { class: "mode", text: "Off (stop only)" });
  const detail = h("p", { class: "reading__more", text: "Enable walk-back in 1 m legs or cut the simulated link anywhere." });

  const enabled = h("input", {
    type: "checkbox",
    checked: false,
    onchange: () => api.setRecovery({ walk_back: enabled.checked }),
  });

  const cutBtn = h("button", {
    class: "button",
    type: "button",
    text: "Cut link",
    onclick: () => api.setRecovery({ cut: !(state.recovery && state.recovery.cut) }),
  });

  const stayBtn = h("button", { class: "button button--go", type: "button", text: "Stay here", onclick: () => api.resumeRecovery() });
  const probeFwd = h("button", { class: "button", type: "button", text: "Look fwd", onclick: () => api.probeRecovery(0.3, 0, 3) });
  const probeBack = h("button", { class: "button", type: "button", text: "Look back", onclick: () => api.probeRecovery(-0.3, 0, 3) });
  const probeLeft = h("button", { class: "button", type: "button", text: "Look left", onclick: () => api.probeRecovery(0, 0.3, 3) });
  const probeRight = h("button", { class: "button", type: "button", text: "Look right", onclick: () => api.probeRecovery(0, -0.3, 3) });
  const waitBox = h("div", { class: "sim-wait", hidden: true },
    h("p", { class: "reading__more", text: "Choose what Cerber does next:" }),
    h("div", { class: "sim-actions" }, stayBtn, probeFwd, probeBack, probeLeft, probeRight));

  const card = h("section", { class: "readings sim-card", "aria-label": "Link-loss walk-back" },
    h("div", { class: "reading" },
      h("p", { class: "reading__name" }, "Link-loss walk-back", h("span", { class: "mark", text: "simulated" })),
      status,
      detail,
      h("div", { class: "sim-checks" },
        h("label", { class: "sim-check" }, enabled, " Walk back in legs (1 m · 5 s listen)")),
      h("div", { class: "sim-actions" }, cutBtn),
      waitBox));

  function show() {
    card.hidden = isReal() || !state.map;
    if (card.hidden) return;
    const r = state.recovery;
    enabled.checked = !!(r && r.enabled);
    put(status, labelOf(r));
    const recText = r && r.record_s > 0 ? `Record: ${num(r.record_s, 1)} s` : "Record: empty";
    const why = r && r.reason ? ` · ${r.reason}` : "";
    put(detail, recText + why);
    const isCut = !!(r && r.cut);
    put(cutBtn, isCut ? "Restore link" : "Cut link");
    cutBtn.classList.toggle("button--stop", isCut);
    cutBtn.disabled = !state.online;
    waitBox.hidden = !(r && r.state === "wait");
  }

  on("recovery", show);
  on("map", show);
  on("online", show);
  on("odom", show);
  on("walk", show);
  show();
  return card;
}
