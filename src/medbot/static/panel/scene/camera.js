// The camera: OrbitControls with damping around a point on the floor, never
// under the floor, and the moves the scene makes itself: fit the map, the
// three-quarter view, the view from the top, the glide of `fly-to`.
//
// A view is { x, y, azimuth, polar, distance }: the map point looked at,
// the angle around it (0: from the south, the map's +y up the screen), the
// angle from straight above, and how far away.

import { PerspectiveCamera, Vector3 } from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { clamp, turn } from "./util.js";

export const FOV = 40;                      // degrees, up and down. Narrow: walls lean less at the picture's edge
const THREE_QUARTER = { azimuth: -0.55, polar: 0.92 };
const TOP_POLAR = 0.002;                    // not 0: straight down, "up the screen" has no meaning for the controls
const MAX_POLAR = 1.44;                     // 82.5 degrees: a little above the floor is as low as the camera goes
const MIN_HEIGHT = 0.1;                     // metres. The camera's own height never goes under this
const GLIDE_MS = 650;
const REST_MS = 140;                        // no change for this long: the camera rests
const FLY_MAX_M = 9;                        // fly-to comes at least this close

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

export function createRig(dom, { onChange, onRest }) {
  const camera = new PerspectiveCamera(FOV, 1, 0.1, 400);
  const controls = new OrbitControls(camera, dom);
  controls.enableDamping = true;
  controls.dampingFactor = 0.14;
  controls.screenSpacePanning = false;      // a pan slides along the floor: the point looked at stays on it
  controls.zoomToCursor = true;
  controls.minPolarAngle = TOP_POLAR;
  controls.maxPolarAngle = MAX_POLAR;
  controls.minDistance = 0.8;
  controls.maxDistance = 200;

  let glide = null;        // { from, to, start } while the camera moves on its own
  let restTimer = 0, moving = false, touched = false;
  let box = null;          // what Fit shows: { x0, y0, x1, y1, top } in the map's frame

  const here = () => {
    const d = camera.position.clone().sub(controls.target), distance = d.length();
    return { x: controls.target.x, y: -controls.target.z, azimuth: Math.atan2(d.x, d.z), polar: Math.acos(clamp(d.y / distance, -1, 1)), distance };
  };

  function place(v) {
    const polar = clamp(v.polar, TOP_POLAR, MAX_POLAR), distance = clamp(v.distance, controls.minDistance, controls.maxDistance);
    controls.target.set(v.x, 0, -v.y);
    camera.position.set(
      v.x + distance * Math.sin(polar) * Math.sin(v.azimuth),
      distance * Math.cos(polar),
      -v.y + distance * Math.sin(polar) * Math.cos(v.azimuth),
    );
    camera.lookAt(controls.target);
  }

  function changed() {
    moving = true;
    clearTimeout(restTimer);
    restTimer = setTimeout(() => { moving = false; onRest(); }, REST_MS);
    onChange();
  }
  controls.addEventListener("change", changed);
  // The operator takes the camera: a glide under way ends where it is.
  controls.addEventListener("start", () => { glide = null; touched = true; });
  const wheel = () => { glide = null; touched = true; };
  dom.addEventListener("wheel", wheel, { passive: true });

  // How far away the camera must be, looking from this angle at this point, to have the whole box in the picture.
  function distanceFor(v, aspect) {
    const { azimuth: az, polar } = v;
    const sp = Math.sin(polar), cp = Math.cos(polar), sa = Math.sin(az), ca = Math.cos(az);
    const fwd = new Vector3(-sp * sa, -cp, -sp * ca), right = new Vector3(ca, 0, -sa), up = new Vector3().crossVectors(right, fwd);
    // A margin around the map: the buttons, the pins' names, and air.
    const tanV = Math.tan((FOV * Math.PI) / 360) * 0.86, tanH = Math.tan((FOV * Math.PI) / 360) * aspect * 0.9;
    let need = controls.minDistance;
    const p = new Vector3();
    for (const x of [box.x0, box.x1]) for (const y of [box.y0, box.y1]) for (const z of [0, box.top]) {
      p.set(x - v.x, z, -(y - v.y));
      const depth = p.dot(fwd);
      need = Math.max(need, Math.abs(p.dot(right)) / tanH - depth, Math.abs(p.dot(up)) / tanV - depth);
    }
    return need;
  }

  const fitted = (angles) => {
    const v = { ...angles, x: (box.x0 + box.x1) / 2, y: (box.y0 + box.y1) / 2 };
    return { ...v, distance: distanceFor(v, camera.aspect) };
  };

  function glideTo(to) {
    touched = true;
    glide = { from: here(), to, start: performance.now() };
    changed();
  }

  return {
    camera,
    controls,
    get moving() { return moving || !!glide; },

    // What Fit shows, in the map's frame. The first one also sets the start: three-quarter, fitted.
    // Until the operator touched the camera, a better box (the cells came) sets it again.
    setBox(next) {
      box = next;
      const size = Math.hypot(box.x1 - box.x0, box.y1 - box.y0);
      controls.maxDistance = Math.max(20, 4 * size);
      camera.far = 2 * controls.maxDistance + size;
      camera.updateProjectionMatrix();
      if (!touched) { place(fitted(THREE_QUARTER)); controls.update(); changed(); }
    },

    resize(width, height) {
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (box && !touched) { place(fitted(THREE_QUARTER)); controls.update(); } // still the start view: fit it to the new shape
    },

    // The three buttons, and fly-to.
    view(name) {
      if (!box) return;
      const now = here();
      if (name === "fit") glideTo(fitted({ azimuth: now.azimuth, polar: now.polar }));
      else if (name === "top") glideTo({ ...now, azimuth: 0, polar: TOP_POLAR });
      else glideTo({ ...now, ...THREE_QUARTER });
    },
    flyTo(x, y) {
      const now = here();
      glideTo({ ...now, x, y, distance: Math.min(now.distance, FLY_MAX_M) });
    },
    get top() { return here().polar < 0.05; },

    // Turns the camera around its point as a drag would. For scene/perf.html.
    orbit(angle) {
      glide = null;
      const now = here();
      place({ ...now, azimuth: now.azimuth + angle });
      controls.update();
    },

    // Each frame. True while the camera still moves on its own (a glide, or the damping after a drag).
    update(now) {
      if (glide) {
        const t = clamp((now - glide.start) / GLIDE_MS, 0, 1), k = ease(t), { from, to } = glide;
        place({
          x: from.x + (to.x - from.x) * k, y: from.y + (to.y - from.y) * k,
          azimuth: turn(from.azimuth, to.azimuth, k),
          polar: from.polar + (to.polar - from.polar) * k,
          // Distances are felt as ratios: half-way in time is the geometric middle.
          distance: from.distance * (to.distance / from.distance) ** k,
        });
        if (t >= 1) glide = null;
      }
      const moved = controls.update(); // sends "change" itself when the camera moved
      // Zooming to the pointer can pull the camera down along the pointer's line: not under the floor.
      if (camera.position.y < MIN_HEIGHT) { camera.position.y = MIN_HEIGHT; camera.lookAt(controls.target); }
      return moved || !!glide;
    },

    dispose() {
      clearTimeout(restTimer);
      dom.removeEventListener("wheel", wheel);
      controls.dispose();
    },
  };
}
