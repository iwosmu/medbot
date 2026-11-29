// The link-loss card in /panel (issues #11, #14): the twin runs the robot's own
// watchdog (onboard/medbot_watchdog.py, through medbot/twin/recovery.py) on its
// simulated clock, so the walk back shown here is the one Cerber walks. Its
// numbers (speed, legs, listens) come from the watchdog in each message, never
// from this page. Everything on the card is the simulation.

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { askOpen } from "./fold.js";
import { num } from "./words.js";

// "Walk back in legs (1 m · 5 s listen)", from the watchdog's own numbers.
function switchWords(r) {
  const w = r && r.watchdog;
  if (!w) return " Walk back in legs";
  return ` Walk back in legs (${num(w.leg_m, 1)} m at ${num(w.back_mps, 2)} m/s · ${num(w.listen_s, 0)} s listen)`;
}

function labelOf(r) {
  if (r && r.state === "drive" && r.enabled && !r.linked) return r.cut ? "Link cut · the watchdog acts once the robot walks" : "No link here · the watchdog acts once the robot walks";
  if (!r || r.state === "drive") return r && r.enabled ? "Armed · link up" : "Off (stop only)";
  if (r.state === "pause") return `Link lost · pause (${num(r.countdown_s, 1)} s)`;
  if (r.state === "back") return `Walking back · leg ${r.leg}` + (r.bumped ? " · against a wall" : "");
  if (r.state === "listen") return `Listening after leg ${r.leg} (${num(r.countdown_s, 1)} s)`;
  if (r.state === "wait") return "Walked back · waits for answer";
  if (r.state === "probe") return `Looking for connection (${num(r.countdown_s, 1)} s)`;
  return r.state;
}

const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

export function createRecovery() {
  const status = h("span", { class: "sec__aside recovery__state", text: "Off (stop only)" });
  const detail = h("p", { class: "task__line", text: "Switch on the robot's watchdog with its walk back, or cut the simulated link anywhere." });
  const switchText = document.createTextNode(switchWords(null));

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
    h("p", { class: "task__line", text: "Choose what Cerber does next:" }),
    h("div", { class: "sim-actions" }, stayBtn, probeFwd, probeBack, probeLeft, probeRight));

  // A section that opens and closes (fold.js): its state at the right of the header. It opens by itself when the
  // simulated link is lost, since the operator answers here.
  const card = h("section", { class: "sec recovery", "aria-label": "Link-loss walk-back" },
    h("div", { class: "sec__head" }, h("h2", { text: "Link loss" }), h("span", { class: "mark", text: "simulated" }), status),
    detail,
    h("div", { class: "sim-checks" },
      h("label", { class: "sim-check" }, enabled, switchText)),
    h("div", { class: "sim-actions" }, cutBtn),
    waitBox);
  let wasLost = false;

  function show() {
    card.hidden = isReal() || !state.map;
    if (card.hidden) return;
    const r = state.recovery;
    enabled.checked = !!(r && r.enabled);
    put(switchText, switchWords(r));
    // The header says the state in a few words; the rest of the sentence goes under it.
    const [head, ...rest] = labelOf(r).split(" · ");
    put(status, head);
    const lost = !!(r && (r.cut || (r.state && r.state !== "drive")));
    if (lost && !wasLost) askOpen(card);
    wasLost = lost;
    const recText = r && r.record_s > 0 ? `Record: ${num(r.record_s, 1)} s` : "Record: empty";
    const why = r && r.reason ? ` · ${r.reason}` : "";
    put(detail, (rest.length ? capital(rest.join(" · ")) + ". " : "") + recText + why);
    const isCut = !!(r && r.cut);
    put(cutBtn, isCut ? "Restore link" : "Cut link");
    cutBtn.classList.toggle("button--stop", isCut);
    cutBtn.disabled = !state.online;
    waitBox.hidden = !(r && r.state === "wait");
    // The answer travels over the link: with none, the robot cannot hear it (the server refuses it too).
    for (const b of [stayBtn, probeFwd, probeBack, probeLeft, probeRight]) b.disabled = !state.online || !(r && r.linked);
  }

  on("recovery", show);
  on("map", show);
  on("online", show);
  on("odom", show);
  on("walk", show);
  show();
  return card;
}
