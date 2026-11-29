// The panel: makes the menu, the scene and the robot, and wires what the
// operator does on the floor to the api. Everything else the three parts do
// themselves, from `state` and its events (docs/panel/CONTRACTS.md §6).
//
// It is a simulation and a viewer: a click walks the twin, never Cerber.
// With the real robot (state.odom, or real walks allowed) a click places the
// real robot while "The robot is here" is under way, and else, with
// --allow-walk, plans a real walk there: a path and its length, and nothing
// moves until "Walk here" (menu/walk.js). Without --allow-walk it walks nothing.

import { state, on, emit, isReal } from "./state.js";
import * as api from "./api.js";
import { createMenu } from "./menu/index.js";
import { pressClosedNameBox, tagTakesClick } from "./menu/tags.js";
import { createScene } from "./scene/index.js";
import { createRobot } from "./robot/index.js";
import { createVoice } from "./voice/index.js";
import { createRecordDrive } from "./record-drive.js";
import { startPlaces, placeTakesClick } from "./places.js";
import { startPlanFloor } from "./planfloor.js";
import { startAreas } from "./areas.js";
import { startFloors } from "./floors.js";
import { startEvac } from "./evac/index.js";
import { pressClosedPlaceBox } from "./menu/places.js";
import { drillTakesClick } from "./drill/index.js";
import { addThemeSwitch } from "./theme.js";

const ASKED_MS = 2000; // a path that comes this soon after a click is the answer to that click

createMenu(document.getElementById("menu"));
const scene = createScene(document.getElementById("scene"));
// Still when it stands: a model that breathes would have the scene draw the whole space for ever.
scene.setRobot(createRobot({ breathe: false }));
// The call card in the corner of the stage: Cerber's camera, and the voice link to the person it has found (issue #6).
// On the simulated twin the card's picture is the scene seen from the twin's place: the scene draws it (setEye).
createVoice(document.getElementById("stage"), { eye: scene.setEye });
createRecordDrive();

let asked = null; // the last click on the floor: { x, y, at }
on("floor-click", ({ x, y }) => {
  if (tagTakesClick(x, y)) return; // a tag chip is armed: the click is where the tag goes, nothing walks or is placed
  if (pressClosedNameBox() || pressClosedPlaceBox()) return; // that press said "never mind" to the name box: it is not a wish to walk there
  if (drillTakesClick(x, y)) return; // the fire drill (a simulation): the click is where its fire starts, nothing walks
  if (placeTakesClick(x, y)) return; // "Add place" or "Move": the click is the place's, nothing walks
  // "The robot is here": the first click is its place, the second where it faces.
  const p = state.placing;
  if (p) {
    if (!p.at) return api.setPlacing({ at: { x, y } });
    api.setPlacing(null);
    api.placeRobot(p.at.x, p.at.y, Math.atan2(y - p.at.y, x - p.at.x));
    return;
  }
  if (isReal()) {
    const w = state.walk;
    if (w && w.allowed) {
      if (w.state === "walking") return emit("say", { text: "A walk is under way: Stop it first.", kind: "info" });
      return api.planWalk(x, y);
    }
    return emit("say", { text: "Real walks are off: start medbot with --allow-walk. The panel does not walk the real robot now; the Drive page does.", kind: "info" });
  }
  asked = { x, y, at: performance.now() };
  api.goto(x, y);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && state.placing) api.setPlacing(null);
});
on("pin-move", ({ id, x, y }) => api.updateIncident(id, { x, y }));
on("pin-click", ({ id }) => api.select(id));

// A click where Cerber cannot stand, with a free place close by: the twin walks to that place
// instead. The operator is told, so the goal mark beside the click is no surprise.
on("path", (path) => {
  if (!path || !path.snapped || !path.goal || !asked || performance.now() - asked.at > ASKED_MS) return;
  const moved = Math.hypot(path.goal.x - asked.x, path.goal.y - asked.y);
  asked = null;
  emit("say", { text: "Cerber cannot stand there. It walks to the nearest free place, " + moved.toFixed(1) + " m from your click.", kind: "info" });
});

// For the browser's console and for browser checks, as window.medbotMap is on the drive page.
window.medbotPanel = { state, api, scene };

// The listeners are in place before anything loads, so none of them misses the first events.
api.start().then(() => Promise.all([startPlaces(), startPlanFloor(), startAreas(), startFloors()]).then(startEvac)).catch((e) => {
  console.error(e);
  emit("say", { text: "The panel could not start: " + e.message, kind: "warn" });
});

// The menu's switch between the light look and the dark ops look (theme.js, ops.css).
addThemeSwitch(document.querySelector("#menu .head__links"));
