// The places on the drive page's small map (src/medbot/places.py, docs/places.md): exits, ways in,
// AEDs and the rest, as small signs, the name under the pointer. Read only: they are added and changed
// in the panel. Only with --map; without one this file adds nothing to the page.
//
// It waits for map.js to draw the map (window.medbotMap, the "medbot-map" event) and puts each sign at
// its place in the map's frame. It asks /api/places again every few seconds, so a place added in the
// panel shows here too.

import { sign } from "./places-icons.js";

const ASK_MS = 4000;
let layer = null, toggle = null, places = [], kinds = [], shown = true;

function draw() {
  const map = window.medbotMap;
  if (!map || !map.canvas) return;
  const sheet = map.canvas.parentElement;
  if (!layer) {
    layer = Object.assign(document.createElement("div"), { className: "map-places" });
    layer.setAttribute("aria-label", "Places on the map");
    sheet.append(layer);
    // A switch in the map's key: the places on or off. On at the start.
    const key = document.querySelector("#map .key");
    if (key) {
      toggle = Object.assign(document.createElement("button"), { type: "button", className: "small quiet places-toggle" });
      toggle.addEventListener("click", () => { shown = !shown; draw(); });
      key.after(toggle);
    }
  }
  layer.hidden = !shown;
  if (toggle) {
    toggle.hidden = !places.length;
    toggle.textContent = shown ? "Hide places" : "Show places (" + places.length + ")";
    toggle.setAttribute("aria-pressed", String(shown));
  }
  const groupOf = (kind) => (kinds.find((k) => k.kind === kind) || {}).group;
  const labelOf = (kind) => (kinds.find((k) => k.kind === kind) || { label: kind }).label;
  layer.replaceChildren(...places.map((p) => {
    const [c, r] = map.toPixel(p.x, p.y);
    const one = document.createElement("div");
    one.className = "map-place";
    one.tabIndex = 0;
    one.style.left = (100 * c) / map.width + "%";
    one.style.top = (100 * r) / map.height + "%";
    const name = Object.assign(document.createElement("span"), { className: "place__name" });
    name.textContent = p.name + " · " + labelOf(p.kind);
    one.setAttribute("aria-label", name.textContent);
    one.append(sign(p.kind, groupOf(p.kind)), name);
    return one;
  }));
}

async function ask() {
  try {
    const r = await fetch("/api/places");
    if (r.ok) {
      const j = await r.json();
      const key = JSON.stringify(j.places);
      if (key !== JSON.stringify(places)) { places = j.places; kinds = j.kinds; draw(); }
    }
  } catch { /* medbot restarts: ask again */ }
  setTimeout(ask, ASK_MS);
}

// A new map from the phone has its own places: the old map's go, the new ones come with the next answer.
let mapName = null;
window.addEventListener("medbot-map", () => {
  const name = window.medbotMap && window.medbotMap.name;
  if (mapName !== null && name !== mapName) places = [];
  mapName = name;
  draw();
});
(async () => {
  const r = await fetch("/api/map").catch(() => null);
  if (!r || !r.ok || !(await r.json()).map) return; // no map: no places
  if (window.medbotMap) draw();
  ask();
})();
