// The panel: makes the menu, the scene and the robot, and wires what the
// operator does on the floor to the api. Everything else the three parts do
// themselves, from `state` and its events (docs/panel/CONTRACTS.md §6).

import { on, emit } from "./state.js";
import * as api from "./api.js";
import { createMenu } from "./menu/index.js";
import { createScene } from "./scene/index.js";
import { createRobot } from "./robot/index.js";

createMenu(document.getElementById("menu"));
const scene = createScene(document.getElementById("scene"));
scene.setRobot(createRobot());

on("floor-click", ({ x, y }) => api.goto(x, y));
on("pin-move", ({ id, x, y }) => api.updateIncident(id, { x, y }));
on("pin-click", ({ id }) => api.select(id));

// The listeners are in place before anything loads, so none of them misses the first events.
api.start().catch((e) => {
  console.error(e);
  emit("say", { text: "The panel could not start: " + e.message, kind: "warn" });
});
