// A real walk to a clicked point (medbot --allow-walk; src/medbot/nav/walk.py,
// docs/autonomy.md). Shown only with the real robot (state.isReal). A click on
// the floor plans (main.js); here the operator reads the plan's length and
// presses "Walk here", or Cancel. While it walks: how far, and the check
// against the odometry. Stop and Space stop it (cerber.js).

import { state, on, isReal } from "../state.js";
import * as api from "../api.js";
import { h, put } from "./dom.js";
import { walkWords } from "../odom.js";
import { createAhead, pollAhead } from "../../ahead.js";

export function createWalk() {
  const title = h("span", { class: "task__statetext", text: "Walk" });
  const line = h("p", { class: "task__line walk__line", text: " " });
  const fill = h("i");
  const bar = h("div", { class: "bar walk__bar", role: "progressbar", "aria-label": "Walked of the plan", hidden: true }, fill);
  const go = h("button", { class: "button button--go", type: "button", text: "Walk here", onclick: () => state.walk && state.walk.plan && api.goWalk(state.walk.plan.id) });
  const cancel = h("button", { class: "button", type: "button", text: "Cancel", onclick: () => api.forgetWalk() });
  const buttons = h("div", { class: "task__buttons", hidden: true }, go, cancel);
  const ahead = createAhead({ brief: true });  // the phone's sectors ahead, and the warning (nav/watch.py)
  // One row of the Mission section: "Walk" and the state at the right; the plan and its buttons under it.
  const block = h("div", { class: "walk task", role: "group", "aria-label": "Real walk", hidden: true },
    h("div", { class: "task__row" }, h("span", { class: "task__name", text: "Walk" }), h("span", { class: "task__state" }, title)),
    h("div", { class: "task__more" }, line, bar, buttons, ahead.node));
  pollAhead(ahead.update, () => !block.hidden);

  function show() {
    const w = isReal() ? walkWords(state.walk, state.walkNote) : null;
    block.hidden = !w;
    if (!w) return;
    // --walk-free: a plan the map gave no path for is a straight line (nav/walk.py "direct").
    const direct = w.kind === "plan" && state.walk.plan && state.walk.plan.direct;
    put(title, w.kind === "idle" ? "Click the floor" : w.title + (direct ? ", straight" : ""));
    title.title = direct ? "A straight line: the map gives no path (" + direct + ")" : w.kind === "idle" ? "Click the floor where the robot should go, then Walk here" : "";
    title.parentNode.dataset.kind = ({ warn: "warn", plan: "ask" }[w.kind] || "live"); title.dataset.mode = "odom-" + ({ live: "live", done: "live", plan: "ask", warn: "stale", off: "wait", idle: "wait" }[w.kind] || "wait");
    // Under the row only what stops or warns. The rest is the row's own words, the bar and the path on the map.
    const warning = state.walk.warning ? "Warning: " + state.walk.warning + "." : "";
    // A walk that ended without one step: the robot most likely lies down (its odometry keeps the last height, so
    // the menu cannot tell). Seen on Cerber 2026-11-29: 5 s of turn commands to a robot that lay.
    const x = state.walk.state === "ended" ? state.walk.result : null;
    const still = x && x.outcome === "blocked" && x.walked_m === 0 && /no progress|did not change/.test(x.reason || "");
    const text = still ? "The robot did not move. If it lies down, press P to stand it up." : w.kind === "warn" || w.kind === "off" ? w.line : warning;
    put(line, text || " ");
    line.hidden = !text;
    line.classList.toggle("is-warn", w.kind === "warn" || !!warning);
    bar.hidden = w.progress === null;
    if (w.progress !== null) {
      fill.style.width = Math.round(100 * w.progress) + "%";
      bar.setAttribute("aria-valuenow", String(Math.round(100 * w.progress)));
    }
    buttons.hidden = !w.go;
  }
  on("walk", show);
  on("odom", show);
  show();
  return block;
}
