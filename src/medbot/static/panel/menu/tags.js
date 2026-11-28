// The palette: one chip for each incident type, to drag onto the map.
//
// A drag is made of pointer events and told to the scene as `tag-drag`
// (CONTRACTS.md §6): the menu does not know the floor, the scene does. The
// chip follows the pointer as a ghost until it is over the stage; there the
// scene shows its own mark on the floor. When the scene answers with
// `tag-drop`, a small box opens at that point with a name ready to accept:
// Enter saves, Esc cancels.

import { state, on, emit } from "../state.js";
import * as api from "../api.js";
import { h } from "./dom.js";
import { icon, slug } from "./icons.js";
import { nextName } from "./words.js";

const DRAG_PX = 4; // a press that moves less is a click, not a drag

export function createTags() {
  const palette = h("div", { class: "chips" });
  const part = h("section", { class: "sec tags" },
    h("div", { class: "sec__head" }, h("h2", { text: "Tags" }), h("p", { class: "sec__aside", text: "Drag onto the map" })),
    palette);

  const stage = () => document.getElementById("stage").getBoundingClientRect();
  const overStage = (e) => {
    const box = stage();
    return e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom;
  };

  function makeChip({ type, label }) {
    const chip = h("button", { class: "chip", type: "button", "data-type": type, title: "Drag onto the map" }, icon(type), h("span", { text: label }));

    chip.addEventListener("pointerdown", (down) => {
      if (down.button !== 0) return;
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
        ghost.remove();
        send(phase, e);
      }

      chip.addEventListener("pointermove", move, { signal: drag.signal });
      chip.addEventListener("pointerup", (e) => finish("end", e), { signal: drag.signal });
      chip.addEventListener("pointercancel", (e) => finish("cancel", e), { signal: drag.signal });
      // Esc lets go of the chip without a tag.
      document.addEventListener("keydown", (e) => { if (e.key === "Escape") finish("cancel", last); }, { signal: drag.signal });
    });

    // No pointer: Enter puts the tag where Cerber stands, which is what a
    // tag most often marks. The box opens in the middle of the stage.
    chip.addEventListener("click", (e) => {
      if (e.detail !== 0) return; // a mouse click is the end of a press, not a wish for a tag
      const t = state.twin;
      if (!t) return emit("say", { text: "Drag the tag onto the map.", kind: "info" });
      const box = stage();
      openNameBox({ type, x: t.pose.x, y: t.pose.y, clientX: box.left + box.width / 2, clientY: box.top + box.height / 2, hint: "At Cerber's place" });
    });
    return chip;
  }

  on("types", () => palette.replaceChildren(...state.types.map(makeChip)));
  palette.replaceChildren(...state.types.map(makeChip));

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
  save.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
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
