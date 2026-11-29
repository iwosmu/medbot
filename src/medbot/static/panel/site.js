// This planner opens only the selected site's scan and in-process map simulator.
import { createScene } from "./scene/index.js";
import { createRobot } from "./robot/index.js";
import { readSiteScan, displaySiteScan } from "./site-scan.js";
import { connectSiteWalk } from "./site-walk.js";
import { on } from "./state.js";
import { mountSteering } from "./steering.js";

const byId = (id) => document.getElementById(id);
const siteId = new URLSearchParams(location.search).getAll("site").at(-1);
const scene = createScene(byId("scene"));
scene.setRobot(createRobot({ breathe: false }));
const request = new AbortController();
let walk;

function notify(message) {
  byId("feedback").textContent = message;
}
on("online", (online) => {
  byId("steps").disabled = !online;
  byId("stop").disabled = !online;
});
on("twin", (twin) => {
  byId("position").textContent = twin ? "Simulated position · x " + twin.pose.x.toFixed(1) + " m · y " + twin.pose.y.toFixed(1) + " m" : "";
});
on("floor-click", ({ x, y }) => walk?.goto(x, y));
for (const [id, forward, left] of [["forward", 1, 0], ["back", -1, 0], ["left", 0, 1], ["right", 0, -1]]) {
  byId(id).onclick = () => walk?.step(forward, left);
}
byId("stop").onclick = () => walk?.stop();
byId("zoom-in").onclick = () => scene.adjustView?.(0, 0, 1.15);
byId("zoom-out").onclick = () => scene.adjustView?.(0, 0, 1 / 1.15);
byId("reset-view").onclick = () => scene.homeView?.();

async function open() {
  const response = await fetch("/api/fleet", { cache: "no-store", signal: request.signal });
  if (response.status === 401) return location.replace("/login");
  if (!response.ok) throw new Error("The fleet workspace is unavailable.");
  const site = (await response.json()).sites.find((item) => item.robot_id === siteId);
  if (!site?.map_control || !site.simulated || siteId === "cerber") {
    throw new Error("Select a simulated robot in the medic hub.");
  }
  byId("robot-name").textContent = site.name;
  document.title = site.name + " · Planning · MedBot";
  const bundle = await readSiteScan(siteId, request.signal);
  if (request.signal.aborted) return;
  const { title, caption } = displaySiteScan(site.scene, bundle, request.signal);
  byId("scan-caption").textContent = title + " · " + caption;
  if (!bundle.map) return notify("A scan is needed to plan a walk for this robot.");
  notify("Connecting to the simulator…");
  walk = connectSiteWalk(siteId, notify);
  mountSteering(document.querySelector(".menu__scroll"), siteId, walk);
}
window.addEventListener("pagehide", () => {
  request.abort();
  walk?.close();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});
open().catch((error) => {
  if (!request.signal.aborted) notify(error.message);
});
