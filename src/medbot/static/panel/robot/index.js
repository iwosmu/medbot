// The Cerber model: a DeepRobotics Lite3 built from primitives in code, with
// a gait that follows the speed it is given (docs/panel/CONTRACTS.md §6). No
// model file and no loader: it is there with the page, and nothing has to be
// licensed. About 4,500 triangles, no texture.
//
// Where the proportions come from (both read on 2026-11-28):
// - 0.61 x 0.37 x 0.406 m standing: the vendor's product page, "Standing
//   dimensions approx. 610mm×370mm×406mm", the edition with nothing on its back:
//   https://www.deeprobotics.cn/en/products/detail/7.html
//   Here the 0.61 m is from the camera to the hind knees, which stand out
//   behind the trunk, and the 0.37 m is across the hip motors.
// - Where the hips are, thigh 0.20 m, shank 0.21 m, foot radius 0.022 m: the
//   joint origins in the vendor's URDF, Lite3/urdf/Lite3.urdf in
//   https://github.com/DeepRoboticsLab/URDF_model
//   Its limits also say which way the knees bend: all four backwards.
// - My estimates: the hip axis 0.336 m above the floor (the 0.406 m less the
//   0.07 m of trunk the URDF's collision box has above that axis), the trunk's
//   own length (0.56 m), and the shape and colour of every shell. Which
//   edition Cerber is, is not checked.
//
// Frames. Everything below is in the robot's own frame, which is the map's:
// x ahead, y to the left, z up, metres. One group turns that into three's
// frame (y up): map (x, y, z) is three (x, z, -y).
//
// The gait. A foot on the floor is kept where it is in the frame `object`
// moves in, and the leg is solved for it. So a foot cannot slide, however the
// scene moves the pose: smoothly, ten times a second, or faster than v says
// (the twin's time scale). setMotion says how fast to step; how far a step
// reaches comes from how the pose really moved in the last 0.2 s.

import * as THREE from "three";

// The vendor's numbers (see above).
const STAND = 0.406;                                  // the top of the back above the floor
const HIP_X = 0.1745, HIP_Y = 0.062, HIP_OUT = 0.09735;   // the hip's roll axis from the centre; the thigh's pivot out from that axis
const THIGH = 0.2, SHANK = 0.21012, FOOT_R = 0.022;
// Mine.
const TRUNK_TOP = 0.07;                               // the trunk above the hip axis
const HIP_Z = STAND - TRUNK_TOP;

// The gait.
const V_MAX = 0.3;                // m/s: the twin's limit; the step rate grows up to here
const DUTY = 0.6;                 // the part of a cycle a foot is on the floor: a walking trot, so the pairs overlap
const RATE_SLOW = 1.5, RATE_FAST = 2.3;   // cycles a second, near standing and at V_MAX
const RATE_SETTLE = 3;            // and for the last steps of a stop, back to where the feet belong
const STROKE = 0.1;               // m: the longest way a foot stays down; a body faster than that makes the legs step more often
const LIFT_LOW = 0.028, LIFT_HIGH = 0.05;   // m: how high a foot swings, slow and at V_MAX
const EASE_S = 0.3;               // s: a walk fades in and out over this
const WINDOW_S = 0.2;             // s: the pose's own speed is its change over this long
const CREEP = 0.04;               // m/s: a pose that moves faster than this walks, also when setMotion said nothing
const OFF_PLACE = 0.012;          // m: a standing foot farther than this from its place steps back to it
const LOST = 0.2;                 // m: a foot this far from its place cannot be reached: the pose jumped
const JUMP = 0.25, JUMP_TURN = 0.8;   // m, rad in one update: a teleport, not a walk

// Front left, front right, hind left, hind right: [x sign, y sign, part of the cycle it is late by]. Diagonals step together.
const LEGS = [[1, 1, 0], [1, -1, 0.5], [-1, 1, 0.5], [-1, -1, 0]];
const FOOT_AT = Math.hypot(HIP_X, HIP_Y + HIP_OUT);   // a foot's distance from the centre: what a turn moves it by

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const frac = (value) => value - Math.floor(value);
const wrap = (angle) => Math.atan2(Math.sin(angle), Math.cos(angle));

// --accent of tokens.css. The fallback is the contract's value, for a page without the tokens.
function accentColour() {
  const value = typeof document === "undefined" ? "" : getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();
  return new THREE.Color(value || "#1E9E52");
}

// A box with round edges of radius r. Each face is a grid of (2n + 1)² cells:
// n across each rounded edge, one flat in the middle. The normals are those
// of the round shape, so few cells already look smooth.
function roundedBox(lx, ly, lz, r, n = 2) {
  const cells = 2 * n + 1, box = new THREE.BoxGeometry(lx, ly, lz, cells, cells, cells);
  const position = box.attributes.position, normal = box.attributes.normal, half = [lx / 2, ly / 2, lz / 2];
  const line = (i, flat) => (i <= n ? -flat - r * Math.tan((1 - i / n) * Math.PI / 4) : flat + r * Math.tan(((i - n - 1) / n) * Math.PI / 4));
  const core = [0, 0, 0], out = [0, 0, 0];
  for (let k = 0; k < position.count; k++) {
    for (let axis = 0; axis < 3; axis++) {
      const flat = half[axis] - r, at = line(Math.round(((position.getComponent(k, axis) + half[axis]) / (2 * half[axis])) * cells), flat);
      core[axis] = clamp(at, -flat, flat);   // the nearest point of the box that is r smaller all round
      out[axis] = at - core[axis];           // from there, straight out to the surface
    }
    const length = Math.hypot(out[0], out[1], out[2]);
    position.setXYZ(k, core[0] + (r * out[0]) / length, core[1] + (r * out[1]) / length, core[2] + (r * out[2]) / length);
    normal.setXYZ(k, out[0] / length, out[1] / length, out[2] / length);
  }
  return box;
}

// A flat disc, dark in the middle and clear at the rim: the shadow. The fade is in the vertices, so it needs no texture.
function softDisc(rx, ry, strength, rings = 6, around = 36) {
  const position = [0, 0, 0], colour = [0, 0, 0, strength], index = [];
  for (let k = 1; k <= rings; k++) {
    const t = k / rings, alpha = strength * (1 - t * t) ** 2;
    for (let i = 0; i < around; i++) {
      const a = (i / around) * 2 * Math.PI;
      position.push(rx * t * Math.cos(a), ry * t * Math.sin(a), 0);
      colour.push(0, 0, 0, alpha);
    }
  }
  for (let i = 0; i < around; i++) index.push(0, 1 + i, 1 + ((i + 1) % around));
  for (let k = 0; k < rings - 1; k++) {
    for (let i = 0; i < around; i++) {
      const a = 1 + k * around + i, b = 1 + k * around + ((i + 1) % around);
      index.push(a, a + around, b + around, a, b + around, b);
    }
  }
  const disc = new THREE.BufferGeometry();
  disc.setAttribute("position", new THREE.Float32BufferAttribute(position, 3));
  disc.setAttribute("color", new THREE.Float32BufferAttribute(colour, 4));
  disc.setIndex(index);
  return disc;
}

// The shapes. Returns the object for the scene, the trunk and the three joints of each leg.
function build() {
  const accent = accentColour();
  const shell = (color, roughness) => new THREE.MeshStandardMaterial({ color, roughness, metalness: 0 });
  const white = shell(0xffffff, 0.55), grey = shell(0xc9ccd2, 0.6), dark = shell(0x2b2d31, 0.5);
  const visor = shell(0x1f2125, 0.3), glass = shell(0x0c0d0f, 0.15);
  const green = new THREE.MeshStandardMaterial({ color: accent, roughness: 0.45, metalness: 0, emissive: accent, emissiveIntensity: 0.25 });   // it glows a little, so it stays green in the shade

  const add = (parent, geometry, material, x = 0, y = 0, z = 0) => {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  };
  // Cylinders: three makes them along y, which is the axis of every hip and knee here. These two turn one along x or z.
  const alongX = (geometry) => geometry.rotateZ(-Math.PI / 2);
  const alongZ = (geometry) => geometry.rotateX(Math.PI / 2);

  const object = new THREE.Group();
  object.name = "cerber";
  const model = new THREE.Group();   // the robot's frame inside three's: (x, y, z) -> (x, z, -y)
  model.rotation.x = -Math.PI / 2;
  object.add(model);

  // On the floor: the shadow, and ahead of the nose a mark for where it looks.
  // A little above the floor so they do not fight it for depth; neither writes depth.
  const flat = (material) => Object.assign(material, { transparent: true, depthWrite: false, side: THREE.DoubleSide });
  const shadow = add(model, softDisc(0.46, 0.38, 0.3), flat(new THREE.MeshBasicMaterial({ vertexColors: true })), 0, 0, 0.003);
  shadow.name = "shadow";
  shadow.renderOrder = 1;
  const arrow = new THREE.BufferGeometry();   // an arrow head: tip, left wing, notch, right wing
  arrow.setAttribute("position", new THREE.Float32BufferAttribute([0.46, 0, 0, 0.375, 0.055, 0, 0.405, 0, 0, 0.375, -0.055, 0], 3));
  arrow.setIndex([0, 1, 2, 0, 2, 3]);
  const mark = add(model, arrow, flat(new THREE.MeshBasicMaterial({ color: accent })), 0, 0, 0.005);
  mark.name = "heading";
  mark.renderOrder = 2;

  // The trunk, around the hip axis. Head at +x: a dark visor with the camera in it. Tail at -x: a small grey block.
  const trunk = new THREE.Group();
  trunk.position.z = HIP_Z;
  model.add(trunk);
  add(trunk, roundedBox(0.47, 0.196, 0.082, 0.034), white, 0, 0, 0.029);        // the back: up to TRUNK_TOP
  add(trunk, roundedBox(0.44, 0.17, 0.06, 0.026, 1), grey, 0, 0, -0.022);       // the belly
  add(trunk, roundedBox(0.08, 0.156, 0.076, 0.028), visor, 0.239, 0, 0.014);    // the head: its front is at 0.279
  add(trunk, alongX(new THREE.CylinderGeometry(0.018, 0.018, 0.008, 20)), grey, 0.279, 0, 0.02);    // the camera's ring
  add(trunk, alongX(new THREE.CylinderGeometry(0.011, 0.011, 0.009, 16)), glass, 0.2795, 0, 0.02);  // and its lens: the 0.61 m starts here
  add(trunk, roundedBox(0.06, 0.13, 0.06, 0.024, 1), grey, -0.25, 0, 0.012);    // the tail: its end is at -0.28
  add(trunk, roundedBox(0.1, 0.026, 0.008, 0.004, 1), green, 0.12, 0, TRUNK_TOP - 0.003);   // the one green part: a light on the back, nearer the head

  // A leg: the hip rolls about x, the thigh and the shank pitch about y. One set of shapes for all four.
  const shoulder = new THREE.CylinderGeometry(0.03, 0.03, 0.045, 16);
  const drum = new THREE.CylinderGeometry(0.044, 0.044, 0.05, 24), cap = new THREE.CylinderGeometry(0.026, 0.026, 0.052, 16);
  const thigh = roundedBox(0.062, 0.03, THIGH + 0.036, 0.0145);
  for (let k = 0, p = thigh.attributes.position; k < p.count; k++) {
    p.setX(k, p.getX(k) * (1 - 0.36 * (0.5 - p.getZ(k) / (THIGH + 0.036))));   // narrower towards the knee
  }
  const knee = new THREE.CylinderGeometry(0.02, 0.02, 0.04, 14);
  const shank = alongZ(new THREE.CylinderGeometry(0.0145, 0.011, SHANK, 10, 1, true)).translate(0, 0, -SHANK / 2);
  const foot = new THREE.SphereGeometry(FOOT_R, 12, 8);

  const legs = LEGS.map(([sx, sy]) => {
    const hip = new THREE.Group(), upper = new THREE.Group(), lower = new THREE.Group();
    hip.position.set(sx * HIP_X, sy * HIP_Y, 0);
    upper.position.y = sy * HIP_OUT;
    lower.position.z = -THIGH;
    trunk.add(hip);
    hip.add(upper);
    upper.add(lower);
    add(hip, shoulder, dark, 0, sy * (HIP_OUT - 0.0445), 0);   // from the trunk's side to the drum
    add(upper, drum, dark);                                     // the hip's motor: its outer face is the 0.37 m
    add(upper, cap, grey);
    add(upper, thigh, white, 0, 0, -THIGH / 2);
    add(upper, knee, dark, 0, 0, -THIGH);
    add(lower, shank, grey);
    add(lower, foot, dark, 0, 0, -SHANK).name = "foot";
    return { hip, upper, lower, sy };
  });

  return { object, trunk, legs };
}

// Turns one leg so that its foot's centre is at `at`, a point in the trunk's frame.
function reach(leg, at) {
  const x = at.x - leg.hip.position.x, y = at.y - leg.hip.position.y, z = at.z - leg.hip.position.z;
  // Seen from behind: the thigh's pivot is HIP_OUT beside the roll axis, the foot `down` below the pivot.
  const down = Math.sqrt(Math.max(y * y + z * z - HIP_OUT * HIP_OUT, 1e-6));
  leg.hip.rotation.x = Math.atan2(z, y) - Math.atan2(-down, leg.sy * HIP_OUT);
  // Seen from the side: two links from the pivot to the foot, the knee behind the line between them.
  const far = clamp(Math.hypot(x, down), 0.08, THIGH + SHANK - 1e-4);   // a foot out of reach is not followed, the leg just stretches
  const inKnee = Math.acos(clamp((THIGH * THIGH + SHANK * SHANK - far * far) / (2 * THIGH * SHANK), -1, 1));
  const back = Math.acos(clamp((THIGH * THIGH + far * far - SHANK * SHANK) / (2 * THIGH * far), -1, 1));
  leg.upper.rotation.y = back - Math.atan2(x, down);   // a turn about +y swings a hanging leg backwards
  leg.lower.rotation.y = inKnee - Math.PI;
}

// `breathe: false` gives a model that is still when it stands: update() then
// returns false and the scene can stop drawing. With breathing, something
// always moves, so update() always returns true.
export function createRobot({ breathe = true } = {}) {
  const { object, trunk, legs } = build();

  // A foot: `home` is its place under the hip; x, y is where it is now, in the
  // robot's frame; wx, wy is where it stands, in the frame the robot moves in.
  const feet = LEGS.map(([sx, sy, late], i) => {
    const home = { x: sx * HIP_X, y: sy * (HIP_Y + HIP_OUT) };
    return { leg: legs[i], late, home, x: home.x, y: home.y, lift: 0, wx: 0, wy: 0, swing: false, eased: 0 };
  });
  const offPlace = (f) => Math.hypot(f.x - f.home.x, f.y - f.home.y);

  let v = 0, w = 0;            // what setMotion said
  let placed = false;          // setPose was called at least once
  let last = null;             // the pose at the last update; null: put the feet down afresh
  let moved = false;           // the pose changed in this update
  const seen = [];             // the pose's changes of the last WINDOW_S: {dt, ahead, turn}
  let phase = 0, activity = 0, clock = 0, wasMoving = false;
  let drift = 0;               // what the trunk's sway is behind the legs' phase, after the phase was set anew
  const inverse = new THREE.Matrix4(), point = new THREE.Vector3();

  function update(dt) {
    dt = dt > 0 ? Math.min(dt, 0.1) : 0;
    clock += dt;
    const pose = { x: object.position.x, y: -object.position.z, yaw: object.rotation.y };
    const cos = Math.cos(pose.yaw), sin = Math.sin(pose.yaw);
    const stand = (f) => { f.wx = pose.x + f.x * cos - f.y * sin; f.wy = pose.y + f.x * sin + f.y * cos; };
    const plant = () => {   // all four under the hips, here
      for (const f of feet) Object.assign(f, { x: f.home.x, y: f.home.y, lift: 0, swing: false }), stand(f);
      seen.length = 0;
    };

    // How the pose moved since the last update. A jump is a teleport: the feet go with it.
    moved = false;
    if (!last) plant();
    else {
      const dx = pose.x - last.x, dy = pose.y - last.y, turn = wrap(pose.yaw - last.yaw);
      if (Math.hypot(dx, dy) > JUMP || Math.abs(turn) > JUMP_TURN) plant();
      else if (dt > 0) {
        seen.push({ dt, ahead: dx * cos + dy * sin, turn });
        moved = Math.hypot(dx, dy) > 1e-9 || Math.abs(turn) > 1e-9;
      }
    }
    last = pose;
    let span = 0, ahead = 0, turned = 0;
    for (let i = seen.length - 1; i >= 0; i--) {
      if (span >= WINDOW_S) { seen.splice(0, i + 1); break; }
      span += seen[i].dt; ahead += seen[i].ahead; turned += seen[i].turn;
    }
    const vReal = ahead / Math.max(span, WINDOW_S), wReal = turned / Math.max(span, WINDOW_S);   // over the whole window, so the first frames of a walk count little

    // The feet on the floor stay where they stand: the body moves over them.
    for (const f of feet) {
      if (f.swing) continue;
      const rx = f.wx - pose.x, ry = f.wy - pose.y;
      f.x = rx * cos + ry * sin;
      f.y = ry * cos - rx * sin;
    }
    if (feet.some((f) => !f.swing && offPlace(f) > LOST)) plant();

    const told = Math.abs(v) + Math.abs(w) * FOOT_AT, real = Math.abs(vReal) + Math.abs(wReal) * FOOT_AT;   // m/s at a foot
    // It walks when it is told a speed. Told none, it still walks while the pose goes on moving,
    // and stops in the update the pose stops in: a stop is not held back by the 0.2 s.
    const moving = told > 1e-3 || (real > CREEP && moved);
    const speed = Math.max(told, real);
    const anySwing = () => feet.some((f) => f.swing);
    const unsettled = () => feet.some((f) => f.swing || offPlace(f) > OFF_PLACE);

    // Step rate and step length follow the speed. Standing with a foot out of place: quick steps until all are home.
    const pace = Math.min(speed / V_MAX, 1);
    const rate = moving ? Math.max(RATE_SLOW + (RATE_FAST - RATE_SLOW) * pace, (speed * DUTY) / STROKE) : RATE_SETTLE;
    const half = moving ? DUTY / rate / 2 : 0;   // half the time a foot is down: it lands this far ahead of its place, in time. Standing: on its place.
    const turnCos = Math.cos(wReal * half), turnSin = Math.sin(wReal * half);
    const landing = (f) => ({ x: f.home.x * turnCos - f.home.y * turnSin + vReal * half, y: f.home.x * turnSin + f.home.y * turnCos });

    activity = clamp(activity + (moving ? dt : -dt) / EASE_S, 0, 1);
    const ease = activity * activity * (3 - 2 * activity);
    const height = (LIFT_LOW + (LIFT_HIGH - LIFT_LOW) * pace) * (0.35 + 0.65 * ease);   // the first step of a walk is a low one

    if (dt > 0 && (moving || unsettled())) {
      if (!anySwing() && (!moving || !wasMoving)) {
        // From a stand, the first pair lifts now. To settle, the pair that is farther from home goes first.
        const first = moving || offPlace(feet[0]) + offPlace(feet[3]) >= offPlace(feet[1]) + offPlace(feet[2]) ? 0 : 0.5;
        const to = frac(DUTY - 1e-6 - first);
        drift += phase - to;   // the trunk does not jump with the phase: it catches up below
        drift -= Math.round(drift);
        phase = to;
      }
      const steps = Math.ceil(dt * rate * 16);   // small steps, so no lift or landing is skipped by a long frame
      for (let k = 0; k < steps; k++) {
        const before = phase;
        phase = frac(phase + (dt / steps) * rate);
        for (const f of feet) {
          const was = frac(before + f.late), now = frac(phase + f.late);
          if (!f.swing && was < DUTY && now >= DUTY && (moving || offPlace(f) > OFF_PLACE)) Object.assign(f, { swing: true, eased: 0 });
          if (!f.swing) continue;
          const to = landing(f), s = (now - DUTY) / (1 - DUTY);
          if (now < DUTY || s > 0.999) {   // down again. Also a hair before the end: a foot that touches the floor stands, it does not ride on for one more frame.
            Object.assign(f, { x: to.x, y: to.y, lift: 0, swing: false });
            stand(f);
            continue;
          }
          // Through the air: a share of what is left to the landing place, so a place that moves is still met.
          const eased = (1 - Math.cos(Math.PI * s)) / 2;
          const share = f.eased < 1 - 1e-6 ? (eased - f.eased) / (1 - f.eased) : 1;
          f.x += (to.x - f.x) * share;
          f.y += (to.y - f.y) * share;
          f.eased = eased;
          f.lift = height * Math.sin(Math.PI * s);
        }
      }
    }
    wasMoving = moving;

    // The trunk: two small bobs and one roll for each cycle while it walks, a slow breath while it stands.
    drift *= Math.exp(-dt / 0.15);
    const stride = 4 * Math.PI * (phase + drift), breath = breathe ? (1 - ease) * Math.sin(2 * Math.PI * 0.22 * clock) : 0;
    trunk.position.z = HIP_Z - 0.003 * ease * Math.cos(stride) + 0.0025 * breath;
    trunk.rotation.y = 0.008 * ease * Math.sin(stride) + 0.003 * breath;
    trunk.rotation.x = 0.012 * ease * Math.sin(stride / 2);

    // The legs, from the feet up. A foot is a ball: its centre is FOOT_R above the floor when it stands.
    trunk.updateMatrix();
    inverse.copy(trunk.matrix).invert();
    for (const f of feet) reach(f.leg, point.set(f.x, f.y, FOOT_R + f.lift).applyMatrix4(inverse));

    return breathe || moving || activity > 0 || unsettled();
  }

  update(0);   // stands at the origin before the first frame

  return {
    object,   // three's frame, origin on the floor under the trunk's centre, looking along +x of the map
    // Map frame. The first pose is where the robot appears: its feet come with it.
    setPose(x, y, yaw) {
      object.position.set(x, 0, -y);
      object.rotation.set(0, yaw, 0);
      if (!placed) { placed = true; last = null; }
    },
    // m/s ahead, rad/s to the left.
    setMotion(ahead, turn) {
      v = Number.isFinite(ahead) ? ahead : 0;
      w = Number.isFinite(turn) ? turn : 0;
    },
    update,   // true while something still moves
  };
}
