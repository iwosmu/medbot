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

  let settling = false;
  function changed() {
    if (settling) return;
    moving = true;
    clearTimeout(restTimer);
    restTimer = setTimeout(rest, REST_MS);
    onChange();
  }
  // The camera rests. What the damping still holds is too small to see, but it would wake the camera
  // again and again for a second: one update without damping takes it all at once.
  function rest() {
    settling = true;
    controls.enableDamping = false;
    controls.update();
    controls.enableDamping = true;
    settling = false;
    moving = false;
    onRest();
  }
  controls.addEventListener("change", changed);
  // The operator takes the camera: a glide under way ends where it is.
  controls.addEventListener("start", () => { glide = null; touched = true; });
  const wheel = () => { glide = null; touched = true; };
  dom.addEventListener("wheel", wheel, { passive: true });

  // The view from these angles that has the whole box in the picture, as close and as centred as it can be.
  // Each of the picture's four sides gives the camera a plane it must stay behind, for every corner of the
  // box; the camera goes where the left and right planes meet, or the top and bottom ones, whichever is
  // farther back. Then the point looked at is where the camera's line of sight meets the floor.
  function fitted({ azimuth, polar }) {
    const sp = Math.sin(polar), cp = Math.cos(polar), sa = Math.sin(azimuth), ca = Math.cos(azimuth);
    const fwd = new Vector3(-sp * sa, -cp, -sp * ca), right = new Vector3(ca, 0, -sa), up = new Vector3().crossVectors(right, fwd);
    // Air around the map, for the buttons and the pins' names.
    const half = Math.tan((FOV * Math.PI) / 360), tanH = half * camera.aspect * 0.92, tanV = half * 0.88;
    let left = Infinity, rightmost = Infinity, low = Infinity, high = Infinity;
    const p = new Vector3();
    for (const x of [box.x0, box.x1]) for (const y of [box.y0, box.y1]) for (const z of [box.bottom ?? 0, box.top]) {
      p.set(x, z, -y);
      const across = p.dot(right), above = p.dot(up), deep = p.dot(fwd);
      left = Math.min(left, deep + across / tanH);
      rightmost = Math.min(rightmost, deep - across / tanH);
      low = Math.min(low, deep + above / tanV);
      high = Math.min(high, deep - above / tanV);
    }
    const eye = new Vector3()
      .addScaledVector(right, ((left - rightmost) * tanH) / 2)
      .addScaledVector(up, ((low - high) * tanV) / 2)
      .addScaledVector(fwd, Math.min((left + rightmost) / 2, (low + high) / 2));
    const distance = eye.y / cp; // down the line of sight to the floor
    return { azimuth, polar, distance, x: eye.x + fwd.x * distance, y: -(eye.z + fwd.z * distance) };
  }

  function glideTo(to) {
    touched = true;
    glide = { from: here(), to, start: performance.now() };
    changed();
  }

  function startView() {
    const view = box.startView;
    if (view && view.x >= box.x0 && view.x <= box.x1 && view.y >= box.y0 && view.y <= box.y1) return view;
    return fitted(THREE_QUARTER);
  }

  return {
    camera,
    controls,
    get moving() { return moving || !!glide; },
    reset() {
      glide = null;
      touched = false;
      box = null;
      rest();
    },
    adjust(yaw, pitch, scale) {
      if (!box) return;
      const v = here();
      this.look({ azimuth: v.azimuth + yaw, polar: v.polar + pitch, distance: v.distance / scale });
    },

    // What Fit shows, in the map's frame. The first one also sets the start: three-quarter, fitted.
    // Until the operator touched the camera, a better box (the cells came) sets it again.
    // box.bottom (default 0): the lowest height to keep in the picture, below the floor (the Stack view's floors below).
    setBox(next) {
      box = next;
      const size = Math.hypot(box.x1 - box.x0, box.y1 - box.y0);
      controls.maxDistance = Math.max(20, 4 * size);
      // The point looked at stays near the map: a pan or a zoom away from the pointer cannot lose it.
      controls.cursor.set((box.x0 + box.x1) / 2, 0, -(box.y0 + box.y1) / 2);
      controls.maxTargetRadius = 0.6 * size + 1;
      camera.far = 2 * controls.maxDistance + size;
      camera.updateProjectionMatrix();
      if (!touched) { place(startView()); controls.update(); changed(); }
    },

    // A new box, and the camera to it, fitted from these angles (null: the angles it has): a glide, or a cut when instant.
    frame(next, angles, instant = false) {
      this.setBox(next);
      const now = here(), to = fitted(angles || { azimuth: now.azimuth, polar: now.polar });
      if (!instant) return glideTo(to);
      glide = null;
      touched = true;
      place(to);
      controls.update();
      changed();
    },

    resize(width, height) {
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      if (box && !touched) { place(startView()); controls.update(); }
    },

    // The three buttons, and fly-to.
    view(name) {
      if (!box) return;
      if (name === "home") return glideTo(startView());
      const now = here();
      if (name === "fit") return glideTo(fitted({ azimuth: now.azimuth, polar: now.polar }));
      const angles = name === "top" ? { azimuth: 0, polar: TOP_POLAR } : THREE_QUARTER;
      // From a view of the whole map the new view shows the whole map too: the same distance from another
      // angle would cut an edge off. From close by the camera stays over its place, as close as it was.
      const whole = now.distance > 0.7 * fitted({ azimuth: now.azimuth, polar: now.polar }).distance;
      glideTo(whole ? fitted(angles) : { ...now, ...angles });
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

    // Puts the camera at a view at once: any of x, y, azimuth, polar, distance. For scene/perf.html and browser checks.
    look(v) {
      glide = null;
      touched = true;
      place({ ...here(), ...v });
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
