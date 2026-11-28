// Orthographic illustrations of drill sites; positions use local metres.
const materials = {
  concrete: ["#485a5a", "#344749", "#293e43"],
  pavers: ["#6c8172", "#52685c", "#435c53"],
  ballast: ["#545e60", "#414e54", "#364349"],
  wall: ["#c0cec0", "#92a498", "#718781"],
  glass: ["#8fcfc5", "#67a5a0", "#477e84"],
  amber: ["#e3b16e", "#bc8550", "#936842"],
  steel: ["#8ba8aa", "#68868b", "#506971"],
  leaf: ["#a3bb81", "#76976c", "#597f67"],
  dark: ["#6b736f", "#565e59", "#474f4b"],
  yellow: ["#efd18b", "#c7a96c", "#a58a57"],
};
const initial = { angle: -0.63, tilt: 0.72, zoom: 1 };
const clamp = (n, min, max) => Math.max(min, Math.min(max, n));

function geometry(kind) {
  const blocks = [];
  const box = (x, z, w, d, h, m, y = 0) => blocks.push({ x, z, w, d, h, m, y });
  box(
    0,
    0,
    24,
    17,
    0.38,
    kind === "hangar" ? "concrete" : kind === "pavilion" ? "pavers" : "ballast",
    -0.38,
  );
  if (kind === "hangar") {
    // Open front, rear service door, five exposed portal frames and a marked loading lane.
    box(0, -7.45, 22, 0.4, 3.65, "wall");
    box(2, -7.16, 4.4, 0.14, 2.8, "steel");
    box(2, -7.04, 0.13, 0.09, 2.65, "dark");
    for (const x of [-10, -5, 0, 5, 10]) {
      for (const z of [-6.7, 6]) box(x, z, 0.43, 0.48, 4.1, "steel");
      box(x, -0.35, 0.36, 13.18, 0.3, "steel", 4.1);
    }
    for (const x of [-7.8, -5.4, 6.7]) {
      box(x, -3.5, 2.05, 2, 1.2, "amber");
      box(x, -3.5, 1.89, 1.86, 0.54, "amber", 1.2);
    }
    for (const x of [-9, -6, -3, 0, 3, 6, 9])
      box(x, 2.4, 1.48, 0.22, 0.045, "yellow");
  } else if (kind === "pavilion") {
    // A glass pavilion with a split canopy, outdoor benches and small trees.
    box(0, -0.8, 13.6, 8.7, 0.25, "wall");
    box(0, -4.95, 12.8, 0.22, 2.45, "glass", 0.25);
    for (const x of [-6.35, 0, 6.35])
      for (const z of [-4.6, 3]) box(x, z, 0.38, 0.38, 2.95, "steel", 0.25);
    for (const x of [-3.3, 3.3]) box(x, -3.3, 6.3, 3.3, 0.23, "wall", 3.2);
    for (const x of [-3.5, 3.5]) {
      box(x, 0.45, 2.8, 0.75, 0.34, "amber", 0.65);
      for (const dx of [-1, 1])
        box(x + dx, 0.45, 0.3, 0.45, 0.4, "steel", 0.25);
    }
    for (const x of [-9.1, 9.1])
      for (const z of [-4.1, 1.2, 5.8]) {
        box(x, z, 0.38, 0.38, 1.2, "amber");
        box(x, z, 2, 1.95, 1.38, "leaf", 1.2);
        box(x, z, 1.48, 1.5, 0.66, "leaf", 2.58);
      }
  } else {
    // Twin station platforms, contrasting platform edges, paired rails and sleepers.
    for (const z of [-5.7, 5.7]) {
      box(0, z, 20.8, 3, 0.72, "wall");
      box(0, z - Math.sign(z) * 1.22, 20.55, 0.24, 0.055, "yellow", 0.72);
      for (const x of [-8, -2, 4, 8]) box(x, z, 0.34, 0.34, 2.5, "steel", 0.72);
      box(0, z, 19.3, 2, 0.27, "glass", 3.22);
    }
    for (let x = -10.5; x <= 10.5; x += 1.38)
      box(x, 0, 0.34, 3.4, 0.16, "dark");
    for (const z of [-1.16, 1.16]) box(0, z, 23.25, 0.19, 0.19, "steel", 0.16);
  }
  return blocks;
}

// A box entirely below or behind another box must be drawn first where they overlap.
// Sorting by their centres alone puts a long platform in front of its own back wall.
function paintOrder(blocks, project, eye) {
  const objects = blocks.map((b) => {
    const low = [b.x - b.w / 2, b.y, b.z - b.d / 2],
      high = [b.x + b.w / 2, b.y + b.h, b.z + b.d / 2];
    const corners = [
      [low[0], low[2]],
      [high[0], low[2]],
      [high[0], high[2]],
      [low[0], high[2]],
    ];
    const base = corners.map(([x, z]) => project([x, b.y, z]));
    const top = corners.map(([x, z]) => project([x, b.y + b.h, z]));
    const points = base.concat(top);
    const xs = points.map((p) => p[0]),
      ys = points.map((p) => p[1]);
    return {
      material: materials[b.m],
      low,
      high,
      base,
      top,
      bounds: [
        Math.min(...xs),
        Math.min(...ys),
        Math.max(...xs),
        Math.max(...ys),
      ],
      depth: eye[0] * b.x + eye[1] * (b.y + b.h / 2) + eye[2] * b.z,
      behind: 0,
      ahead: [],
    };
  });
  for (let i = 0; i < objects.length; i++)
    for (let j = i + 1; j < objects.length; j++) {
      const a = objects[i],
        b = objects[j],
        ab = a.bounds,
        bb = b.bounds;
      if (ab[0] >= bb[2] || bb[0] >= ab[2] || ab[1] >= bb[3] || bb[1] >= ab[3])
        continue;
      let aBehind = false,
        bBehind = false;
      for (let axis = 0; axis < 3; axis++) {
        if (Math.abs(eye[axis]) < 0.000001) continue;
        const low = a.high[axis] <= b.low[axis] + 1e-7,
          high = b.high[axis] <= a.low[axis] + 1e-7;
        aBehind ||= eye[axis] > 0 ? low : high;
        bBehind ||= eye[axis] > 0 ? high : low;
      }
      if (aBehind === bBehind) continue;
      const far = aBehind ? a : b,
        near = aBehind ? b : a;
      far.ahead.push(near);
      near.behind++;
    }
  const pending = objects.sort((a, b) => a.depth - b.depth),
    ordered = [];
  while (pending.length) {
    const index = pending.findIndex((o) => o.behind === 0);
    const [object] = pending.splice(Math.max(index, 0), 1);
    ordered.push(object);
    for (const near of object.ahead) near.behind--;
  }
  return ordered;
}

class FleetScene extends HTMLElement {
  connectedCallback() {
    if (this.canvas) {
      this.observer.observe(this);
      this.draw();
      return;
    }
    this.canvas = document.createElement("canvas");
    this.canvas.tabIndex = 0;
    this.canvas.setAttribute(
      "aria-label",
      "Illustrative site model. Drag or use the arrow keys to orbit, plus and minus to zoom, and Home to reset.",
    );
    this.canvas.setAttribute(
      "aria-keyshortcuts",
      "ArrowLeft ArrowRight ArrowUp ArrowDown + - Home",
    );
    this.append(this.canvas);
    this.setScene("hangar");
    let drag = null;
    this.canvas.addEventListener("pointerdown", (e) => {
      if (drag || e.button !== 0) return;
      this.canvas.focus({ preventScroll: true });
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY };
      this.canvas.setPointerCapture(e.pointerId);
    });
    this.canvas.addEventListener("pointermove", (e) => {
      if (!drag || e.pointerId !== drag.id) return;
      this.orbit((e.clientX - drag.x) * 0.009, (e.clientY - drag.y) * 0.006);
      drag.x = e.clientX;
      drag.y = e.clientY;
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
      this.canvas.addEventListener(name, (e) => {
        if (drag?.id === e.pointerId) drag = null;
      });
    }
    this.canvas.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.scale(Math.exp(-e.deltaY * 0.001));
      },
      { passive: false },
    );
    this.canvas.addEventListener("keydown", (e) => {
      switch (e.key) {
        case "ArrowLeft":
          this.orbit(-0.15, 0);
          break;
        case "ArrowRight":
          this.orbit(0.15, 0);
          break;
        case "ArrowUp":
          this.orbit(0, 0.1);
          break;
        case "ArrowDown":
          this.orbit(0, -0.1);
          break;
        case "+":
        case "=":
          this.scale(1.12);
          break;
        case "-":
        case "_":
          this.scale(1 / 1.12);
          break;
        case "Home":
          Object.assign(this, initial);
          this.draw();
          break;
        default:
          return;
      }
      e.preventDefault();
    });
    this.observer = new ResizeObserver(() => this.draw());
    this.observer.observe(this);
  }
  disconnectedCallback() {
    this.observer?.disconnect();
  }
  setScene(name) {
    Object.assign(this, initial);
    this.blocks = geometry(name);
    const summary = {
      hangar: "Open hangar with a loading lane and stacked crates.",
      pavilion: "Glass pavilion with benches and two rows of trees.",
      depot: "Two station platforms alongside parallel rails.",
    }[name];
    this.canvas?.setAttribute(
      "aria-label",
      (summary || "Illustrative site model.") +
        " Drag or use arrow keys to orbit, plus or minus to zoom, and Home to reset.",
    );

    this.trail = [];
    this.draw();
  }
  orbit(yaw, pitch) {
    this.angle += yaw;
    this.tilt = clamp(this.tilt + pitch, 0.25, 1.3);
    this.draw();
  }
  scale(f) {
    if (!Number.isFinite(f) || f <= 0) return;
    this.zoom = clamp(this.zoom * f, 0.55, 2.4);
    this.draw();
  }
  position(x, z) {
    if (!Number.isFinite(x) || !Number.isFinite(z)) return;
    if (
      this.trail.length &&
      this.trail.at(-1)[0] === x &&
      this.trail.at(-1)[1] === z
    )
      return;
    this.trail.push([x, z]);
    if (this.trail.length > 200) this.trail.shift();
    this.draw();
  }
  draw() {
    if (!this.canvas || !this.blocks) return;
    const w = this.clientWidth,
      h = this.clientHeight;
    if (!w || !h) return;
    const dpr = Math.min(devicePixelRatio, 2),
      c = this.canvas.getContext("2d");
    if (!c) return;
    const bw = Math.round(w * dpr),
      bh = Math.round(h * dpr);
    if (this.canvas.width !== bw || this.canvas.height !== bh) {
      this.canvas.width = bw;
      this.canvas.height = bh;
    }
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, h);
    const ca = Math.cos(this.angle),
      sa = Math.sin(this.angle),
      ct = Math.cos(this.tilt),
      st = Math.sin(this.tilt);
    // Fit the slab's 24 by 17 metre footprint and roofline at every orbit angle.
    const footprint = Math.hypot(24, 17);
    const size =
      Math.min(
        (w * 0.94) / footprint,
        (h * 0.94) / (footprint * st + 4.8 * ct),
      ) * this.zoom;
    const eye = [sa * ct, st, ca * ct];
    const project = ([x, y, z]) => [
      w * 0.5 + (x * ca - z * sa) * size,
      h * 0.5 + ((x * sa + z * ca) * st - (y - 2) * ct) * size,
    ];
    const path = (points) => {
      c.beginPath();
      points.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
    };
    const line = (points, ink, width) => {
      path(points.map(project));
      c.lineWidth = width;
      c.strokeStyle = ink;
      c.stroke();
    };
    for (let i = -42; i <= 42; i += 3) {
      line(
        [
          [i, -0.5, -42],
          [i, -0.5, 42],
        ],
        "#294044",
        0.65,
      );
      line(
        [
          [-42, -0.5, i],
          [42, -0.5, i],
        ],
        "#294044",
        0.65,
      );
    }
    const face = (points, ink) => {
      path(points);
      c.closePath();
      c.fillStyle = ink;
      c.fill();
      c.strokeStyle = "rgba(16,37,38,.39)";
      c.lineWidth = 0.55;
      c.stroke();
    };
    const visible = [-eye[2], eye[0], eye[2], -eye[0]];
    for (const { base, top, material } of paintOrder(
      this.blocks,
      project,
      eye,
    )) {
      for (let i = 0; i < 4; i++) {
        if (visible[i] <= 1e-7) continue;
        const j = (i + 1) % 4;
        face([base[i], base[j], top[j], top[i]], material[1 + (i % 2)]);
      }
      face(top, material[0]);
    }
    if (this.trail.length) {
      line(
        this.trail.map(([x, z]) => [x, 0.4, z]),
        "#ffc481",
        2,
      );
      const [x, z] = this.trail.at(-1),
        [px, py] = project([x, 0.45, z]);
      c.beginPath();
      c.arc(px, py, 4.5, 0, Math.PI * 2);
      c.fillStyle = "#ffd095";
      c.fill();
    }
  }
}
customElements.define("fleet-scene", FleetScene);
