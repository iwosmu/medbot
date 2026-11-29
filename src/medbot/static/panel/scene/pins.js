// The pins: one DOM element for each incident, put on its place by
// CSS2DRenderer, with exactly the markup of CONTRACTS.md §6:
//
//   <div class="pin pin--fire" data-id="k3f9"><i></i><span>Fire 1</span></div>
//
// panel.css styles them (the menu package), and hides their names when the
// Labels layer is off. The classes set here: `is-selected`, `is-dragging`,
// and `pin--ghost` for the pin shown while a chip is dragged from the menu.
// The dot's centre is the place (§7.12). The scene moves a pin with
// `transform` only, and sets nothing on its <i>.
//
// A press and release in one place is `pin-click`. A drag moves the pin
// along the floor and ends as `pin-move`. Moving a pin draws no new 3D
// picture: only the labels are placed again.

import { Group } from "three";
import { inWords } from "../areas.js";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on, emit } from "../state.js";
import { CLICK_PX } from "./util.js";

const HOLD_MS = 1500; // a moved pin stays where it was let go this long at most, until the server's answer is here

const classOf = (type) => "pin pin--" + String(type).replace(/_/g, "-");

function element(type, name) {
  const el = document.createElement("div");
  el.className = classOf(type);
  el.append(document.createElement("i"), Object.assign(document.createElement("span"), { textContent: name }));
  el.style.touchAction = "none"; // a finger's drag is the pin's, not the page's
  return el;
}

// pickFloor: the scene's own. placeLabels: draws the labels again, at once.
export function createPins({ pickFloor, placeLabels }) {
  const object = new Group();
  const pins = new Map();   // id -> { el, at (the CSS2DObject), incident, held }
  let ghost = null;         // { el, at, type } while a chip is dragged over the floor

  const put = (at, x, y, z = 0) => at.position.set(x, z, -y);
  // A find of the simulated search ("source": "sim") says so on the map, as in the list.
  const shownName = (incident) => incident.name + (incident.source === "sim" ? " (simulated)" : "");

  function make(incident) {
    const el = element(incident.type, shownName(incident));
    el.dataset.id = incident.id;
    el.style.pointerEvents = "auto"; // the layer around the pins lets the pointer through to the canvas; a pin takes it
    const pin = { el, at: new CSS2DObject(el), incident, held: null };
    object.add(pin.at);

    el.addEventListener("pointerdown", (down) => {
      if (down.button !== 0) return;
      down.preventDefault();
      // Only the selected pin moves with the pointer. A drag that starts on any other pin is the camera's
      // (index.js gives the canvas the press), so turning the view does not move an incident that
      // happens to be under the pointer. A press and release in place selects it; then it can be moved.
      if (pin.incident.id !== state.selected) {
        const press = new AbortController();
        el.addEventListener("pointerup", (up) => {
          if (Math.hypot(up.clientX - down.clientX, up.clientY - down.clientY) <= CLICK_PX) emit("pin-click", { id: pin.incident.id });
        }, { signal: press.signal });
        const over = () => { press.abort(); window.removeEventListener("pointerup", over); window.removeEventListener("pointercancel", over); };
        window.addEventListener("pointerup", over);
        window.addEventListener("pointercancel", over);
        return;
      }
      el.setPointerCapture(down.pointerId);
      // Where on the dot it was taken: the pin does not jump under the pointer.
      const box = el.getBoundingClientRect();
      const dx = down.clientX - (box.left + box.width / 2), dy = down.clientY - (box.top + box.height / 2);
      const far = (e) => Math.hypot(e.clientX - down.clientX, e.clientY - down.clientY) > CLICK_PX;
      const drag = new AbortController();
      let dragging = false;
      const end = () => {
        drag.abort();
        el.classList.remove("is-dragging");
        show(pin);
      };
      el.addEventListener("pointermove", (e) => {
        if (!dragging && !far(e)) return;
        if (!dragging) {
          dragging = true;
          el.classList.add("is-dragging");
          show(pin);
        }
        const at = pickFloor(e.clientX - dx, e.clientY - dy);
        if (!at) return;
        pin.held = at;
        put(pin.at, at.x, at.y, pin.incident.z);
        placeLabels();
      }, { signal: drag.signal });
      el.addEventListener("pointerup", (e) => {
        end();
        if (!dragging) return emit("pin-click", { id: pin.incident.id });
        const at = pickFloor(e.clientX - dx, e.clientY - dy);
        if (at) {
          // It stays here until the incident comes back with its new place.
          pin.held = at;
          setTimeout(() => { if (pin.held === at) release(pin); }, HOLD_MS);
          put(pin.at, at.x, at.y, pin.incident.z);
          emit("pin-move", { id: pin.incident.id, x: at.x, y: at.y });
        } else release(pin); // let go outside the floor: back to where it was
        placeLabels();
      }, { signal: drag.signal });
      el.addEventListener("pointercancel", () => { end(); release(pin); }, { signal: drag.signal });
    });
    return pin;
  }

  function release(pin) {
    pin.held = null;
    put(pin.at, pin.incident.x, pin.incident.y, pin.incident.z);
    placeLabels();
  }

  function show(pin) {
    const { el, incident } = pin;
    const dragging = el.classList.contains("is-dragging");
    el.className = classOf(incident.type) + (incident.id === state.selected ? " is-selected" : "") + (dragging ? " is-dragging" : "");
    // On the map the pin stands in its room, so its name is enough: "Fire 1". The selected one says the room too:
    // "Fire 1 · in Kitchen". Short names leave the map readable where incidents are close together.
    const span = el.lastElementChild, full = shownName(incident) + inWords(incident.x, incident.y);
    const label = incident.id === state.selected ? full : shownName(incident);
    if (span.textContent !== label) span.textContent = label;
    if (el.title !== full) el.title = full;
    // CSS2DRenderer writes each pin's z-index itself, nearest on top. This puts the one in the hand over the selected one over the rest.
    pin.at.renderOrder = dragging ? 3 : incident.id === state.selected ? 2 : 0;
  }

  // The incidents changed: keep the elements that stay, so a drag under way goes on.
  function sync() {
    const live = new Set();
    for (const incident of state.incidents) {
      live.add(incident.id);
      let pin = pins.get(incident.id);
      if (!pin) pins.set(incident.id, (pin = make(incident)));
      const moved = incident.x !== pin.incident.x || incident.y !== pin.incident.y;
      pin.incident = incident;
      if (moved && !pin.el.classList.contains("is-dragging")) pin.held = null; // the answer to a move, or another tab moved it
      if (!pin.held) put(pin.at, incident.x, incident.y, incident.z);
      show(pin);
    }
    for (const [id, pin] of pins) {
      if (live.has(id)) continue;
      object.remove(pin.at); // takes the element out of the page too
      pins.delete(id);
    }
    placeLabels(); // now, not at the next frame: a new pin is on its place when the event returns
  }

  function dropGhost() {
    if (!ghost) return;
    object.remove(ghost.at);
    ghost = null;
  }

  const off = [
    on("incidents", sync), on("areas", sync), on("layers", sync),
    on("selected", () => {
      for (const pin of pins.values()) show(pin);
      placeLabels(); // the selected pin goes over the others now, not at the next picture
    }),
    // A chip from the menu on its way to the floor: a ghost pin under the pointer, and `tag-drop` where it is let go.
    on("tag-drag", ({ type, clientX, clientY, phase }) => {
      const at = phase === "cancel" ? null : pickFloor(clientX, clientY);
      if (!at || phase === "end") dropGhost();
      else {
        if (!ghost || ghost.type !== type) {
          dropGhost();
          const known = state.types.find((t) => t.type === type);
          const el = element(type, known ? known.label : type);
          el.classList.add("pin--ghost");
          el.style.pointerEvents = "none";
          ghost = { el, at: new CSS2DObject(el), type };
          ghost.at.renderOrder = 4;
          object.add(ghost.at);
        }
        put(ghost.at, at.x, at.y);
      }
      if (at && phase === "end") emit("tag-drop", { type, x: at.x, y: at.y, clientX, clientY });
      placeLabels();
    }),
  ];
  sync();

  return {
    object,
    dispose() {
      off.forEach((stop) => stop());
      dropGhost();
      for (const pin of pins.values()) object.remove(pin.at);
      pins.clear();
    },
  };
}
