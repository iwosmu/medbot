import { createScene } from "./panel/scene/index.js";
import { displaySiteScan, readSiteScan } from "./panel/site-scan.js";

class FleetScene extends HTMLElement {
  connectedCallback() {
    this.view = createScene(this);
    const canvas = this.querySelector("canvas");
    canvas.tabIndex = 0;
    canvas.setAttribute("aria-label", "LiDAR view. Drag to orbit, scroll to zoom, or use the arrow keys, plus, minus and Home.");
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
    this.view?.dispose();
  }

  async setSite(site, signal) {
    displaySiteScan(site.scene, null);
    const caption = document.getElementById("scan-caption");
    const title = document.getElementById("scene-name");
    title.textContent = "Loading scan…";
    caption.textContent = "";
    try {
      const bundle = await readSiteScan(site.robot_id, signal);
      if (signal.aborted) return;
      const copy = displaySiteScan(site.scene, bundle, signal);
      title.textContent = copy.title;
      caption.textContent = copy.caption;
    } catch (error) {
      if (signal.aborted) return;
      displaySiteScan(site.scene, {});
      title.textContent = "Scan unavailable";
      caption.textContent = error.message;
    }
  }

  scale(factor) {
    this.view.adjustView?.(0, 0, factor);
  }
}

customElements.define("fleet-scene", FleetScene);
