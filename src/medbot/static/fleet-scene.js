import { createScene } from "./panel/scene/index.js";
import { displaySiteScan, readSiteScan } from "./panel/site-scan.js";
import { createRobot } from "./panel/robot/index.js";
import { state } from "./panel/state.js";
import { clearStationLayers, displayStationMap, refreshStationAnnotations, sceneData, showPose } from "./fleet-planning-map.js";

// The 3D view reads its colours from the page's tokens once, when it is built (panel/scene/util.js).
// The ops look (panel/ops.css) gives it a black stage, grey lines and a white robot, as on the panel.
// Every rule in ops.css starts with :root[data-theme="ops"], so it touches only panel and scene parts.
function opsLook() {
  document.documentElement.dataset.theme = "ops";
  let link = document.querySelector('link[href$="/panel/ops.css"]');
  if (link?.sheet) return Promise.resolve();
  if (!link) {
    link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/static/panel/ops.css" });
    document.head.append(link);
  }
  return new Promise((done) => {
    link.addEventListener("load", done, { once: true });
    link.addEventListener("error", done, { once: true });
    setTimeout(done, 3000);
  });
}
const look = opsLook();

class FleetScene extends HTMLElement {
  connectedCallback() {
    this.ready ??= look.then(() => this.build());
  }

  build() {
    if (this.view || !this.isConnected) return;
    this.view = createScene(this, { viewOnly: true });
    this.view.setRobot(createRobot({ breathe: false }));
    this.onReturn = async () => {
      if (document.hidden || this.site?.robot_id !== "cerber" || !state.map || this.loading) return;
      const map = state.map;
      if (this.refreshingAnnotations === map) return;
      this.refreshingAnnotations = map;
      try {
        const copy = await refreshStationAnnotations(map, this.signal);
        if (copy && this.isConnected) this.describe(copy.title, copy.caption);
      } finally {
        if (this.refreshingAnnotations === map) this.refreshingAnnotations = null;
      }
    };
    window.addEventListener("focus", this.onReturn);
    document.addEventListener("visibilitychange", this.onReturn);
    const canvas = this.querySelector("canvas");
    canvas.tabIndex = 0;
    canvas.setAttribute("aria-label", "Map preview. Drag to turn it, or use the arrow keys, plus, minus and Home.");
    canvas.addEventListener("keydown", (event) => {
      const steps = {
        ArrowLeft: [-0.15, 0, 1], ArrowRight: [0.15, 0, 1],
        ArrowUp: [0, -0.12, 1], ArrowDown: [0, 0.12, 1],
        "+": [0, 0, 1.15], "=": [0, 0, 1.15], "-": [0, 0, 1 / 1.15],
      };
      if (event.key === "Home") this.view.homeView?.();
      else if (steps[event.key]) this.view.adjustView?.(...steps[event.key]);
      else return;
      event.preventDefault();
    });
  }

  disconnectedCallback() {
    this.site = null;
    this.ready = null;
    window.removeEventListener("focus", this.onReturn);
    document.removeEventListener("visibilitychange", this.onReturn);
    this.view?.dispose();
    this.view = null;
  }

  async setSite(site, signal) {
    this.site = site;
    this.signal = signal;
    this.loading = true;
    await this.ready;
    if (signal.aborted || this.site !== site) return;
    this.poseRequest = 0;
    clearStationLayers();
    displaySiteScan(site.scene, null);
    document.getElementById("sim-position").textContent = "";
    this.describe("Loading map…", "");
    try {
      if (site.robot_id === "cerber") {
        await this.refreshStationMap(signal);
      } else {
        const bundle = await readSiteScan(site.robot_id, signal);
        if (signal.aborted || this.site !== site) return;
        const copy = displaySiteScan(site.scene, bundle, signal);
        this.describe(copy.title, copy.caption);
      }
    } catch (error) {
      if (signal.aborted || this.site !== site) return;
      displaySiteScan(site.scene, {});
      this.describe("Map unavailable", error.message);
    } finally {
      if (this.site === site) this.loading = false;
    }
  }

  describe(title, caption) {
    document.getElementById("scene-name").textContent = title;
    document.getElementById("scan-caption").textContent = caption;
  }

  async refreshStationMap(signal) {
    const { map } = await sceneData("/api/map", signal);
    if (signal.aborted || !this.site) return;
    const previous = state.map;
    if (map && previous && map.name === previous.name &&
        map.version === previous.version && map.model_rev === previous.model_rev) return;
    const copy = await displayStationMap(map, signal);
    if (copy) this.describe(copy.title, copy.caption);
  }

  async refreshPose(granted) {
    const site = this.site, signal = this.signal;
    if (!site || this.loading || signal.aborted) return;
    const request = ++this.poseRequest, station = site.robot_id === "cerber";
    let snapshot = null;
    try {
      // A phone scan can replace the station floor while the medic is watching.
      if (station) await this.refreshStationMap(signal);
      if (site.simulated && state.map && (station || granted)) {
        const path = station ? "/api/twin/state" : "/api/fleet/" + encodeURIComponent(site.robot_id) + "/twin/state";
        snapshot = await sceneData(path, signal);
      }
    } catch {
      // A revoked grant or missing simulation clears the old pose on the next render.
    }
    if (signal.aborted || this.site !== site || request !== this.poseRequest) return;
    showPose(snapshot);
    const p = snapshot?.pose;
    document.getElementById("sim-position").textContent = p
      ? "Simulated position x " + p.x.toFixed(1) + " m, y " + p.y.toFixed(1) + " m"
      : "";
  }

  scale(factor) {
    this.view?.adjustView?.(0, 0, factor);
  }
}

customElements.define("fleet-scene", FleetScene);
