// The space: a stub until the 3D scene (T5) is here. A flat picture seen
// from above on a 2D canvas, so that mock mode can be seen to work: the
// cells, the twin as a dot with a line for its heading, the path, the pins.
// No camera: the map is fitted to the stage.
//
// It keeps what docs/panel/CONTRACTS.md §6 asks of the scene: it reads
// `state` and listens to its events itself; pickFloor is pure math; a press
// and release within 5 px and 400 ms on the floor is `floor-click`; it
// answers `tag-drag` with `tag-drop`; pins are DOM elements
// <div class="pin pin--fire" data-id="…"><i></i><span>Fire 1</span></div>,
// centred on their place as CSS2DRenderer centres them; it moves the robot
// it was given (setPose, setMotion, update); it draws only after a change.

import { state, on, emit } from "../state.js";

const CLICK_PX = 5, CLICK_MS = 400;

export function createScene(container) {
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%";
  const pins = document.createElement("div");
  const note = document.createElement("p");
  note.style.cssText = "position:absolute;left:0;right:0;top:45%;text-align:center;color:var(--text-2);pointer-events:none";
  // The stub's own look for a pin, so one can be seen before panel.css has any. :where() weighs nothing: any rule of panel.css wins.
  const look = document.createElement("style");
  look.textContent = ":where(.pin){position:absolute;left:0;top:0;display:flex;flex-direction:column;align-items:center;font-size:12px;cursor:grab;user-select:none;white-space:nowrap}"
    + ":where(.pin i){width:14px;height:14px;border-radius:50%;background:var(--pin);border:2px solid var(--surface)}"
    + ":where(.pin.is-selected i){outline:2px solid var(--pin)}";
  container.append(look, canvas, pins, note);
  const ctx = canvas.getContext("2d");

  const css = getComputedStyle(document.documentElement);
  const token = (name) => css.getPropertyValue(name).trim();
  const rgb = (name) => [1, 3, 5].map((i) => parseInt(token(name).slice(i, i + 2), 16));

  let cells = null, walkable = null, picture = null; // of state.map
  let view = { x: 0, y: 0, scale: 60 };               // the map point at the stage's middle, and pixels for one metre
  let robot = null, ghost = null, held = null;        // held: a pin under the pointer {id, x, y}
  let width = 1, height = 1, frame = 0, last = 0;

  const toScreen = (x, y) => [width / 2 + (x - view.x) * view.scale, height / 2 - (y - view.y) * view.scale];

  // Where on the floor (the plane z = 0) a point of the screen is. null outside the stage.
  function pickFloor(clientX, clientY) {
    const box = container.getBoundingClientRect();
    if (clientX < box.left || clientX > box.right || clientY < box.top || clientY > box.bottom) return null;
    return { x: view.x + (clientX - box.left - width / 2) / view.scale, y: view.y - (clientY - box.top - height / 2) / view.scale };
  }

  function requestRender() {
    if (!frame) frame = requestAnimationFrame(render);
  }

  function fit() {
    const m = state.map;
    if (!m) return;
    const w = m.width * m.resolution, h = m.height * m.resolution;
    view = { x: m.origin[0] + w / 2, y: m.origin[1] + h / 2, scale: 0.92 * Math.min(width / w, height / h) };
  }

  function resize() {
    const box = container.getBoundingClientRect(), dpr = Math.min(devicePixelRatio || 1, 2);
    width = Math.max(1, box.width);
    height = Math.max(1, box.height);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    fit();
    requestRender();
  }

  // The cells as a small picture, one pixel for each: painted once, then scaled.
  function paint() {
    picture = null;
    const m = state.map;
    if (!m || !cells) return;
    const colours = { floor: rgb("--surface"), area: rgb("--accent-soft"), wall: rgb("--text-2") };
    const tint = state.layers.walkable && walkable;
    const out = new ImageData(m.width, m.height);
    for (let i = 0; i < cells.length; i++) {
      if (!cells[i]) continue; // not seen: the stage shows through
      out.data.set(cells[i] === 2 ? colours.wall : tint && walkable[i] === 2 ? colours.area : colours.floor, 4 * i);
      out.data[4 * i + 3] = 255;
    }
    picture = document.createElement("canvas");
    picture.width = m.width;
    picture.height = m.height;
    picture.getContext("2d").putImageData(out, 0, 0);
  }

  async function loadMap() {
    const m = state.map;
    cells = walkable = null;
    note.textContent = m ? "" : "No map. Start medbot with --map, or open /panel?mock=1.";
    paint();
    fit();
    requestRender();
    if (!m) return;
    const bytes = async (address) => {
      try {
        const r = await fetch(address);
        if (!r.ok) return null;
        const b = new Uint8Array(await r.arrayBuffer());
        return b.length === m.width * m.height ? b : null;
      } catch { return null; }
    };
    const [c, w] = await Promise.all([bytes(m.cells), m.walkable ? bytes(m.walkable) : null]);
    if (state.map !== m) return; // another map came meanwhile
    cells = c;
    walkable = w;
    if (!cells) note.textContent = "The map's cells did not load.";
    paint();
    requestRender();
  }

  const colourOf = (type) => "var(--" + type.replace(/_/g, "-") + ")";

  function makePins() {
    pins.replaceChildren(...state.incidents.map((incident) => {
      const pin = document.createElement("div");
      pin.className = "pin pin--" + incident.type + (incident.id === state.selected ? " is-selected" : "");
      pin.dataset.id = incident.id;
      pin.style.setProperty("--pin", colourOf(incident.type));
      pin.style.touchAction = "none";
      pin.append(document.createElement("i"), Object.assign(document.createElement("span"), { textContent: incident.name }));
      // A press and release in one place is pin-click; a drag moves the pin and ends as pin-move.
      pin.addEventListener("pointerdown", (down) => {
        if (down.button !== 0) return;
        down.preventDefault();
        pin.setPointerCapture(down.pointerId);
        const drag = new AbortController();
        const far = (e) => Math.hypot(e.clientX - down.clientX, e.clientY - down.clientY) > CLICK_PX;
        pin.addEventListener("pointermove", (e) => {
          const at = far(e) && pickFloor(e.clientX, e.clientY);
          if (at) held = { id: incident.id, ...at };
          requestRender();
        }, { signal: drag.signal });
        pin.addEventListener("pointerup", (e) => {
          drag.abort();
          const at = far(e) && pickFloor(e.clientX, e.clientY);
          held = null;
          if (at) emit("pin-move", { id: incident.id, ...at });
          else if (!far(e)) emit("pin-click", { id: incident.id });
          requestRender();
        }, { signal: drag.signal });
        pin.addEventListener("pointercancel", () => { drag.abort(); held = null; requestRender(); }, { signal: drag.signal });
      });
      return pin;
    }));
    placePins(); // now, not at the next frame: a new pin is never seen in the corner
  }

  function placePins() {
    for (const pin of pins.children) {
      const incident = state.incidents.find((i) => i.id === pin.dataset.id);
      if (!incident) continue;
      const at = held && held.id === incident.id ? held : incident;
      const [x, y] = toScreen(at.x, at.y);
      pin.style.transform = "translate(-50%,-50%) translate(" + x.toFixed(1) + "px," + y.toFixed(1) + "px)";
    }
  }

  function render(now) {
    frame = 0;
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
    last = now;
    const dpr = canvas.width / width, m = state.map, t = state.twin;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    if (m && picture) {
      const [left, top] = toScreen(m.origin[0], m.origin[1] + m.height * m.resolution);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(picture, left, top, m.width * m.resolution * view.scale, m.height * m.resolution * view.scale);
    }

    if (state.layers.path && state.path) {
      ctx.strokeStyle = token("--accent");
      ctx.lineWidth = 3;
      ctx.lineJoin = ctx.lineCap = "round";
      ctx.beginPath();
      state.path.points.forEach(([x, y], i) => (i ? ctx.lineTo(...toScreen(x, y)) : ctx.moveTo(...toScreen(x, y))));
      ctx.stroke();
      const [gx, gy] = toScreen(state.path.goal.x, state.path.goal.y);
      ctx.beginPath();
      ctx.arc(gx, gy, 6, 0, 2 * Math.PI);
      ctx.stroke();
    }

    if (t) {
      const [x, y] = toScreen(t.pose.x, t.pose.y);
      const radius = (state.robot ? state.robot.radius : 0.4) * view.scale;
      ctx.fillStyle = token("--accent-soft");
      ctx.strokeStyle = token("--accent");
      ctx.lineWidth = 1;
      ctx.beginPath(); // the robot's radius: what must stay clear of everything
      ctx.arc(x, y, radius, 0, 2 * Math.PI);
      ctx.fill();
      ctx.stroke();
      ctx.lineWidth = 3;
      ctx.beginPath(); // its heading
      ctx.moveTo(x, y);
      ctx.lineTo(x + Math.cos(t.pose.yaw) * radius, y - Math.sin(t.pose.yaw) * radius);
      ctx.stroke();
      ctx.fillStyle = token("--accent-strong");
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, 2 * Math.PI);
      ctx.fill();
    }

    if (ghost) { // a chip on its way to the floor
      ctx.strokeStyle = token("--" + ghost.type.replace(/_/g, "-"));
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(...toScreen(ghost.x, ghost.y), 9, 0, 2 * Math.PI);
      ctx.stroke();
    }

    placePins();

    if (robot && robot.update(dt)) requestRender(); // the model still moves: one more frame
  }

  // The floor: a press and release in one place, soon enough, is a click. A stub has no camera to give the rest to.
  let press = null;
  canvas.addEventListener("pointerdown", (e) => { if (e.button === 0) press = { x: e.clientX, y: e.clientY, at: e.timeStamp }; });
  canvas.addEventListener("pointerup", (e) => {
    const p = press;
    press = null;
    if (!p || Math.hypot(e.clientX - p.x, e.clientY - p.y) > CLICK_PX || e.timeStamp - p.at > CLICK_MS) return;
    const at = pickFloor(e.clientX, e.clientY);
    if (at) emit("floor-click", at);
  });

  const off = [
    on("map", loadMap),
    on("twin", (t) => {
      if (robot) {
        robot.setPose(t.pose.x, t.pose.y, t.pose.yaw);
        robot.setMotion(t.v, t.w);
      }
      requestRender();
    }),
    on("path", requestRender),
    on("incidents", makePins),
    on("selected", makePins),
    on("layers", () => { paint(); requestRender(); }),
    on("fly-to", ({ x, y }) => { view = { ...view, x, y }; requestRender(); }),
    on("tag-drag", ({ type, clientX, clientY, phase }) => {
      const at = phase === "cancel" ? null : pickFloor(clientX, clientY);
      ghost = at && phase !== "end" ? { type, ...at } : null;
      if (at && phase === "end") emit("tag-drop", { type, x: at.x, y: at.y, clientX, clientY });
      requestRender();
    }),
  ];
  const watch = new ResizeObserver(resize);
  watch.observe(container);
  resize();
  if (state.map) loadMap();
  makePins();

  return {
    pickFloor,
    setRobot(r) { robot = r; requestRender(); },
    dispose() {
      off.forEach((stop) => stop());
      watch.disconnect();
      cancelAnimationFrame(frame);
      look.remove(); canvas.remove(); pins.remove(); note.remove();
    },
  };
}
