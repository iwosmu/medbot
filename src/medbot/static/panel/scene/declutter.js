// Labels that would lie on one another: the less important one gives way, so the one that stays can be read.
//
// What never gives way: an incident's disc, the label of the pin that is selected, under the pointer or in
// the hand, and the sign of the place that is selected, under the pointer or a shown route's end. What can:
// a place's sign, a route's label, a pin's name, a room's name, in that order of rank. A label gives way to a
// thing of its own rank or a higher one that it meets. Of two signs that meet, the kind that matters more in
// an emergency stays (SIGN_ORDER). A pin's name that would lie on a disc, a sign or a better name stands on
// another side of its dot first (left, then above, then below), and gives way only if every side is taken. A route's label is the one thing
// that may lie over a sign. A room's name (rank 5) gives way to everything.
//
// A label that gave way keeps its box (visibility, not display: panel.css), so the next look measures the
// same boxes and the answer does not flip.

const RANK = { fixed: 0, sign: 0.5, route: 1, pin: 2, room: 5 };
const SIGN_ORDER = ["aed", "bleeding_control_kit", "exit", "entry", "assembly_point", "first_aid_kit", "fire_extinguisher", "fire_alarm", "stretcher", "stairs", "elevator"];
const NAME_GAP_PX = 8;   // a pin's name stands this far from its dot (panel.css: .pin span)
const SIDES = ["left", "above", "below"]; // the other places a pin's name can stand (panel.css: .pin span[data-side])
const PIN_ORDER = ["fire", "casualty", "hazard", "blocked", "sim-person", "sim_person", "access-point", "access_point", "note"];
const GAP_PX = 3;        // labels closer than this read as one
const EVERY_MS = 120;    // the boxes are measured at most this often: reading them makes the browser lay the page out

const meet = (a, b, gap) => a[0] < b[2] + gap && b[0] < a[2] + gap && a[1] < b[3] + gap && b[1] < a[3] + gap;

// items: [{ box: [left, top, right, bottom], rank, fixed, owner, alt, over }]. Lower rank wins; among equals the
// earlier one. owner: a thing never gives way to its own other part. alt: more boxes the thing can take, in
// order, when its own is taken. over(k): true for a kept thing k this one may lie on all the same.
// Returns { gone, moved }: the indexes of those that give way (a Set), and index -> which alt box it took (a Map).
export function arrange(items, gap = GAP_PX) {
  const order = items.map((_, i) => i).sort((a, b) => (items[b].fixed ? 1 : 0) - (items[a].fixed ? 1 : 0) || items[a].rank - items[b].rank || a - b);
  const kept = [], gone = new Set(), moved = new Map();
  for (const i of order) {
    const it = items[i];
    const taken = (box) => kept.some((k) => k.rank <= it.rank && (k.owner === undefined || k.owner !== it.owner) && !(it.over && it.over(k)) && meet(k.box, box, gap));
    if (it.fixed || !taken(it.box)) { kept.push(it); continue; }
    const n = (it.alt || []).findIndex((box) => !taken(box));
    if (n < 0) gone.add(i);
    else { moved.set(i, n); kept.push({ ...it, box: it.alt[n] }); }
  }
  return { gone, moved };
}

// The indexes of those that give way.
export function giveWay(items, gap = GAP_PX) { return arrange(items, gap).gone; }

// root: the element the scene's labels live in (CSS2DRenderer's). ask() after the labels were placed.
export function createDeclutter(root) {
  let timer = 0, last = 0;

  function run() {
    timer = 0;
    last = performance.now();
    const items = [], targets = [];
    const add = (el, rank, fixed, owner, more) => {
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return; // not shown at all (out of the picture, a layer off)
      items.push({ box: [r.left, r.top, r.right, r.bottom], rank, fixed, owner, ...more });
      targets.push(fixed ? null : el);
    };
    for (const pin of root.querySelectorAll(".pin")) {
      if (pin.classList.contains("pin--ghost")) continue;
      const dot = pin.firstElementChild, name = pin.lastElementChild;
      const held = pin.classList.contains("is-selected") || pin.classList.contains("is-dragging") || pin.matches(":hover");
      if (held) name.classList.remove("is-crowded");
      const type = PIN_ORDER.findIndex((t) => pin.classList.contains("pin--" + t));
      add(dot, RANK.fixed, true, pin);
      if (held) { add(name, RANK.fixed, true, pin); continue; } // where it is: a name under the pointer does not jump
      // Its boxes come from the pin's own box (the dot unscaled) and the name's size, so they are the same on
      // whichever side the name stands now.
      const p = pin.getBoundingClientRect(), n = name.getBoundingClientRect();
      if (!n.width || !n.height) continue;
      const w = n.width, h = n.height, cx = (p.left + p.right) / 2, cy = (p.top + p.bottom) / 2, g = NAME_GAP_PX;
      items.push({
        box: [p.right + g, cy - h / 2, p.right + g + w, cy + h / 2],
        alt: [[p.left - g - w, cy - h / 2, p.left - g, cy + h / 2], [cx - w / 2, p.top - g - h, cx + w / 2, p.top - g], [cx - w / 2, p.bottom + g, cx + w / 2, p.bottom + g + h]],
        rank: RANK.pin + (type < 0 ? PIN_ORDER.length : type) / 100, fixed: false, owner: pin,
      });
      targets.push(name);
    }
    for (const place of root.querySelectorAll(".place")) {
      const held = place.classList.contains("is-selected") || place.classList.contains("is-target") || place.matches(":hover");
      if (held) place.classList.remove("is-crowded");
      const kind = SIGN_ORDER.indexOf(place.dataset.kind);
      const el = place.firstElementChild || place;
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) continue;
      items.push({ box: [r.left, r.top, r.right, r.bottom], rank: held ? RANK.fixed : RANK.sign + (kind < 0 ? SIGN_ORDER.length : kind) / 100, fixed: held, owner: place, sign: true });
      targets.push(held ? null : place);
    }
    const overSigns = (k) => !!k.sign;
    for (const label of root.querySelectorAll(".fx-label")) add(label, RANK.route, false, label, { over: overSigns });
    for (const label of root.querySelectorAll(".area-label")) add(label, RANK.room, false, label);
    const { gone, moved } = arrange(items);
    targets.forEach((el, i) => {
      if (!el) return;
      el.classList.toggle("is-crowded", gone.has(i));
      if (items[i].alt) { const side = SIDES[moved.get(i)]; if (side) el.dataset.side = side; else delete el.dataset.side; }
    });
  }

  return {
    ask() {
      if (timer) return;
      timer = setTimeout(run, Math.max(0, EVERY_MS - (performance.now() - last)));
    },
    dispose() { clearTimeout(timer); timer = 0; },
  };
}
