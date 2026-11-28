// The stand-in phone's page (/voice/phone): the other end of the voice link, for the bench.
// Its microphone is open for as long as the link is on, as the phone's will be.

import { createLink } from "./link.js";

const $ = (sel) => document.querySelector(sel);
const HEARS = { off: ["off", ""], starting: ["connecting…", ""], on: ["live", "ok"], waiting: ["the operator's page is not on", "bad"], lost: ["lost, trying again", "bad"], failed: ["no connection, trying again", "bad"] };
const HEARD = { off: ["off", ""], starting: ["connecting…", ""], on: ["sending", "ok"], waiting: ["no connection, trying again", "bad"], lost: ["lost, trying again", "bad"], failed: ["no connection, trying again", "bad"], "no microphone": ["no microphone", "bad"] };

const link = createLink("phone", { changed: show, said: (text) => { $("#said").textContent = text; $("#said").hidden = !text; } });
let startedAt = 0, levels = 0;

function show() {
  $("#start").textContent = link.on ? "End the voice link" : "Start the voice link";
  $("#start").classList.toggle("is-on", link.on);
  for (const [id, [text, kind]] of [["#in-state", HEARS[link.hears]], ["#out-state", HEARD[link.heard]]]) { $(id).textContent = text; $(id).dataset.kind = kind; }
  $("#facts").textContent = link.numbers;
  if (link.on && !levels) levels = setInterval(() => { const l = link.levels(); bar("#in-level", l.in); bar("#out-level", l.out); }, 80);
  if (!link.on && levels) { clearInterval(levels); levels = 0; bar("#in-level", 0); bar("#out-level", 0); }
}
function bar(id, value) { $(id).firstElementChild.style.width = `${Math.round(value * 100)}%`; }

$("#start").addEventListener("click", (e) => {
  e.currentTarget.blur();
  if (!link.on) { startedAt = Date.now(); link.start(); } else if (Date.now() - startedAt > 800) link.end();
});
show();
