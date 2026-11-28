// One line for the operator, at the foot of the menu: what anyone `say`s,
// and in words why the twin refused a place or stopped by itself. It goes
// away after a while; a press sends it away sooner.

import { on } from "../state.js";
import { h } from "./dom.js";
import { rejectedWords, searchRefusedWords, stoppedWords } from "./words.js";

const STAYS_MS = { info: 6000, warn: 12000 };

export function createMessages() {
  const text = h("span");
  const line = h("p", { class: "say", role: "status", "aria-live": "polite", hidden: true, title: "Press to dismiss" }, h("i", { class: "say__sign" }), text);
  let timer = 0;

  function hide() {
    clearTimeout(timer);
    line.hidden = true;
  }
  function show(words, kind = "info") {
    if (!words) return;
    clearTimeout(timer);
    text.textContent = words;
    line.dataset.kind = kind === "warn" ? "warn" : "info";
    line.hidden = false;
    // Said again: the line comes in again, so the operator sees it is a new one.
    line.style.animation = "none";
    void line.offsetWidth;
    line.style.animation = "";
    timer = setTimeout(hide, STAYS_MS[line.dataset.kind]);
  }
  line.addEventListener("click", hide);

  on("say", (m) => show(m && m.text, m && m.kind));
  on("rejected", (m) => show(m && m.what === "search" ? searchRefusedWords(m.reason) : rejectedWords(m && m.reason), "warn"));
  on("stopped", (m) => show(stoppedWords(m && m.reason), "warn"));
  return line;
}
