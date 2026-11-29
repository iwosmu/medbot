// The palette: one chip for each incident type. Click a chip, then the map.
//
// A click on a chip arms it (aria-pressed): the next click on the floor is the tag's, the way "Add place"
// works (places.js). main.js asks `tagTakesClick` first on every `floor-click`, so that click walks
// nothing and places nothing else. A small box opens at that point with a name ready to accept: Enter
// saves, Esc cancels. A second click on the armed chip, or Esc, disarms it. While a chip is armed the
// scene shows the tag's mark under the pointer (`tag-drag` with phase "hover", CONTRACTS.md §6).
//
// A drag still works: pointer events told to the scene as `tag-drag`. The chip follows the pointer as a
// ghost until it is over the stage; there the scene shows its own mark, and answers with `tag-drop`.

import { state, on, emit } from "../state.js";
import * as api from "../api.js";
import { setAdding } from "../places.js";
import { h, put } from "./dom.js";
import { icon, slug } from "./icons.js";
import { nextName } from "./words.js";
import { svgElement } from "../../svg.js";

const DRAG_PX = 4; // a press that moves less is a click, not a drag
const IDLE_HINT = ""; // the chips say what they are; the hint comes when one is armed
const ARMED_HINT = "Click the map to place it · Esc cancels";

// The armed chip's type, or null. One at a time, and never with "Add place" at the same time.
let armed = null;
let showArmed = () => {};
const stageBox = () => document.getElementById("stage").getBoundingClientRect();
const overStage = (e) => {
  const box = stageBox();
  return e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom;
};

// While a chip is armed the pointer over the stage carries the tag's mark. Phase "hover": the scene
// draws its ghost pin; the call card does not fade, as it does for a drag (voice/index.js).
let hover = null;
function arm(type) {
  if (hover) { hover.abort(); hover = null; }
  if (armed) emit("tag-drag", { type: armed, clientX: 0, clientY: 0, phase: "cancel" });
  armed = type || null;
  document.documentElement.toggleAttribute("data-placing-tag", !!armed);
  showArmed();
  if (!armed) return;
  if (state.placeAdding) setAdding(null); // one thing waits for the click on the floor, not two
  hover = new AbortController();
  addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse") return;
    emit("tag-drag", { type: armed, clientX: e.clientX, clientY: e.clientY, phase: overStage(e) && !e.buttons ? "hover" : "cancel" });
  }, { signal: hover.signal });
}
export const disarmTag = () => { if (armed) arm(null); };

// main.js asks this first on every click on the floor. True: the click was the tag's, nothing walks.
export function tagTakesClick(x, y) {
  if (!armed) return false;
  const type = armed;
  arm(null);
  openNameBox({ type, x, y, clientX: lastPointer.x, clientY: lastPointer.y });
  return true;
}
// Where the pointer was let go last: the name box opens there.
const lastPointer = { x: innerWidth / 2, y: innerHeight / 2 };
addEventListener("pointerup", (e) => { lastPointer.x = e.clientX; lastPointer.y = e.clientY; }, { capture: true });
addEventListener("keydown", (e) => { if (e.key === "Escape" && armed) arm(null); });

export function createTags() {
  const palette = h("div", { class: "chips" });
  const aside = h("p", { class: "sec__aside tags__hint", role: "status", text: IDLE_HINT });
  const part = h("section", { class: "sec tags" },
    h("div", { class: "sec__head" }, h("h2", { text: "Tags" }), aside),
    palette);

  showArmed = () => {
    put(aside, armed ? ARMED_HINT : IDLE_HINT);
    aside.classList.toggle("is-armed", !!armed);
    for (const chip of palette.children) chip.setAttribute("aria-pressed", String(chip.dataset.type === armed));
  };

  function makeChip({ type, label }) {
    const chip = h("button", { class: "chip", type: "button", "data-type": type, "aria-pressed": "false", title: "Click, then click the map" }, icon(type), h("span", { text: label }));
    let dragged = false; // the click that ends a drag is not a wish to arm the chip

    chip.addEventListener("pointerdown", (down) => {
      if (down.button !== 0) return;
      dragged = false;
      chip.setPointerCapture(down.pointerId); // the chip keeps hearing the pointer over the scene
      const box = chip.getBoundingClientRect();
      const hold = { x: down.clientX - box.left, y: down.clientY - box.top }; // where on the chip it was taken
      const drag = new AbortController();
      const send = (phase, e) => emit("tag-drag", { type, clientX: e.clientX, clientY: e.clientY, phase });
      let ghost = null, last = down;

      function move(e) {
        last = e;
        if (!ghost) {
          if (Math.hypot(e.clientX - down.clientX, e.clientY - down.clientY) < DRAG_PX) return;
          disarmTag(); // a drag is its own way to place a tag
          ghost = chip.cloneNode(true);
          ghost.className = "chip chip--ghost";
          ghost.removeAttribute("title");
          ghost.style.width = box.width + "px";
          document.body.append(ghost);
          chip.classList.add("is-held");
          send("start", down);
        }
        // `translate`, not `transform`: the ghost also grows and shrinks (`scale`), and must do so in its place.
        ghost.style.translate = (e.clientX - hold.x) + "px " + (e.clientY - hold.y) + "px";
        ghost.classList.toggle("is-over", overStage(e)); // over the stage the scene's own mark takes its place
        send("move", e);
      }
      function finish(phase, e) {
        drag.abort();
        if (chip.hasPointerCapture(down.pointerId)) chip.releasePointerCapture(down.pointerId);
        chip.classList.remove("is-held");
        if (!ghost) return;
        dragged = true;
        ghost.remove();
        send(phase, e);
      }

      chip.addEventListener("pointermove", move, { signal: drag.signal });
      chip.addEventListener("pointerup", (e) => finish("end", e), { signal: drag.signal });
      chip.addEventListener("pointercancel", (e) => finish("cancel", e), { signal: drag.signal });
      // Esc lets go of the chip without a tag.
      document.addEventListener("keydown", (e) => { if (e.key === "Escape") finish("cancel", last); }, { signal: drag.signal });
    });

    // A click (or Enter, or Space) arms the chip; a second click disarms it.
    chip.addEventListener("click", () => {
      if (dragged) { dragged = false; return; }
      arm(armed === type ? null : type);
    });
    return chip;
  }

  function showTypes() {
    if (armed && !state.types.some((t) => t.type === armed)) arm(null);
    palette.replaceChildren(...state.types.map(makeChip));
    showArmed();
  }
  on("types", showTypes);
  showTypes();
  // "Add place" waits for the click on the floor now: the tag gives way.
  on("placeAdding", (a) => { if (a) disarmTag(); });

  // CONTRACTS.md §7.3: the scene says where the chip fell, the menu asks for the name and makes the incident.
  on("tag-drop", openNameBox);
  return part;
}

// --- the name box ---------------------------------------------------------------------

let closeOpenBox = null; // only one box at a time

// A press anywhere else closes the box: "never mind". When that press is on the floor, its release is
// a `floor-click` to the scene, which knows nothing of the box, and Cerber would walk there. So the
// press that closed the box is remembered until it is over, and main.js asks here before it sends Cerber off.
let closingPress = false;
export const pressClosedNameBox = () => closingPress;

function openNameBox({ type, x, y, clientX, clientY, hint }) {
  if (closeOpenBox) closeOpenBox();
  const known = state.types.find((t) => t.type === type);
  const label = known ? known.label : type;
  // Only one access point: a second one moves the first (CONTRACTS.md §5), so it keeps its name.
  const first = type === "access_point" && state.incidents.find((i) => i.type === type);
  const suggested = first ? first.name : nextName(label, state.incidents);

  const input = h("input", { class: "namebox__name", type: "text", value: suggested, maxlength: "80", "aria-label": "Name of the new " + label.toLowerCase() + " tag", autocomplete: "off", spellcheck: "false" });
  const save = h("button", { class: "namebox__save", type: "button", "aria-label": "Save", title: "Save" });
  save.append(svgElement("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, [["path", { d: "M3.5 8.5l3 3 6-7", fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round" }]]));
  const card = h("div", { class: "namebox__card" },
    h("div", { class: "namebox__row" }, input, save),
    h("p", { class: "namebox__hint", text: (first ? "Moves the access point here" : hint || "Enter saves") + " · Esc cancels" }));
  // The dot marks the very place the tag will stand; the card stays clear of it.
  const dot = h("i", { class: "namebox__dot pin--" + slug(type) });
  const box = h("div", { class: "namebox", role: "dialog", "aria-label": "Name the tag" }, hint ? null : dot, card);
  document.body.append(box);

  // Above the point when there is room, else below; never off the page.
  const size = { width: card.offsetWidth, height: card.offsetHeight }, gap = 20, edge = 8; // offset sizes: the card is still growing in
  const left = Math.max(edge, Math.min(innerWidth - size.width - edge, clientX - size.width / 2));
  const above = clientY - gap - size.height >= edge;
  const top = above ? clientY - gap - size.height : Math.min(innerHeight - size.height - edge, clientY + gap);
  card.style.translate = Math.round(left) + "px " + Math.round(top) + "px";
  dot.style.translate = clientX + "px " + clientY + "px";

  const life = new AbortController();
  function close() {
    life.abort();
    box.remove();
    if (closeOpenBox === close) closeOpenBox = null;
  }
  closeOpenBox = close;

  async function accept() {
    const name = input.value.trim() || suggested;
    input.disabled = save.disabled = true;
    const made = await api.createIncident({ type, x, y, name });
    if (!made) { // the api has said why; the name is still here to try again
      input.disabled = save.disabled = false;
      return input.focus();
    }
    // Not selected: that would open it in the list and scroll the chips away, and the next tag is often the next thing.
    close();
  }

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); accept(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  });
  save.addEventListener("click", accept);
  // A press anywhere else is "never mind", as Esc is. And only that: see `closingPress`.
  document.addEventListener("pointerdown", (e) => {
    if (card.contains(e.target)) return;
    close();
    closingPress = true;
    // Until that press is over. Heard on the way down to the canvas, and forgotten only after the
    // canvas has heard it too: its `floor-click` comes in between.
    const over = new AbortController();
    const forget = () => { over.abort(); setTimeout(() => { closingPress = false; }, 0); };
    for (const end of ["pointerup", "pointercancel"]) addEventListener(end, forget, { capture: true, signal: over.signal });
  }, { signal: life.signal, capture: true });
  addEventListener("resize", close, { signal: life.signal });

  input.focus();
  input.select();
}
