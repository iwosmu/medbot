// Labels that would lie on one another: the less important one gives way, so the one that stays can be read.
//
// What never gives way: an incident's disc, a place's sign, the label of the pin that is selected, under the
// pointer or in the hand. What can: a route's label, a pin's name, a room's name, in that order of rank.
// A label gives way to a thing of its own rank or a higher one that it meets; a sign (rank 3) is under a
// pin's name (rank 2), so a name may lie over a sign, and a room's name (rank 5) gives way to everything.
//
// A label that gave way keeps its box (visibility, not display: panel.css), so the next look measures the
// same boxes and the answer does not flip.

const RANK = { fixed: 0, route: 1, pin: 2, sign: 3, room: 5 };
const PIN_ORDER = ["fire", "casualty", "hazard", "blocked", "sim-person", "sim_person", "access-point", "access_point", "note"];
const GAP_PX = 3;        // labels closer than this read as one
const EVERY_MS = 120;    // the boxes are measured at most this often: reading them makes the browser lay the page out

const meet = (a, b, gap) => a[0] < b[2] + gap && b[0] < a[2] + gap && a[1] < b[3] + gap && b[1] < a[3] + gap;

// items: [{ box: [left, top, right, bottom], rank, fixed, owner }]. Returns the indexes of those that give way.
// Lower rank wins; among equals the earlier one. owner: a thing never gives way to its own other part.
export function giveWay(items, gap = GAP_PX) {
  const order = items.map((_, i) => i).sort((a, b) => (items[b].fixed ? 1 : 0) - (items[a].fixed ? 1 : 0) || items[a].rank - items[b].rank || a - b);
  const kept = [], gone = new Set();
  for (const i of order) {
    const it = items[i];
    if (!it.fixed && kept.some((k) => k.rank <= it.rank && (k.owner === undefined || k.owner !== it.owner) && meet(k.box, it.box, gap))) gone.add(i);
    else kept.push(it);
  }
  return gone;
}

// root: the element the scene's labels live in (CSS2DRenderer's). ask() after the labels were placed.
export function createDeclutter(root) {
  let timer = 0, last = 0;

  function run() {
    timer = 0;
    last = performance.now();
    const items = [], targets = [];
    const add = (el, rank, fixed, owner) => {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return; // not shown at all (out of the picture, a layer off)
      items.push({ box: [r.left, r.top, r.right, r.bottom], rank, fixed, owner });
      targets.push(fixed ? null : el);
    };
    for (const pin of root.querySelectorAll(".pin")) {
      if (pin.classList.contains("pin--ghost")) continue;
      const dot = pin.firstElementChild, name = pin.lastElementChild;
      const held = pin.classList.contains("is-selected") || pin.classList.contains("is-dragging") || pin.matches(":hover");
      if (held) name.classList.remove("is-crowded");
      const type = PIN_ORDER.findIndex((t) => pin.classList.contains("pin--" + t));
      add(dot, RANK.fixed, true, pin);
      add(name, held ? RANK.fixed : RANK.pin + (type < 0 ? PIN_ORDER.length : type) / 100, held, pin);
    }
    for (const place of root.querySelectorAll(".place")) add(place.firstElementChild || place, RANK.sign, true, place);
    for (const label of root.querySelectorAll(".fx-label")) add(label, RANK.route, false, label);
    for (const label of root.querySelectorAll(".area-label")) add(label, RANK.room, false, label);
    const gone = giveWay(items);
    targets.forEach((el, i) => { if (el) el.classList.toggle("is-crowded", gone.has(i)); });
  }

  return {
    ask() {
      if (timer) return;
      timer = setTimeout(run, Math.max(0, EVERY_MS - (performance.now() - last)));
    },
    dispose() { clearTimeout(timer); timer = 0; },
  };
}
