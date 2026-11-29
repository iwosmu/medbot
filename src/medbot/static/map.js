// The floor map next to the camera. Only when medbot runs with --map; without
// one, this file changes nothing on the page.
//
// The map is a ROS map_server map: a grid of cells, and in /api/map its
// resolution (metres for one cell) and origin (the map point of the
// lower-left corner). x goes right, y goes up.
//
// For later work (the robot's and a person's place on the map), the frame is
// in window.medbotMap once the map is drawn:
//   toPixel(x, y)  -> [column, row] in the grid, with fractions; row 0 is the top
//   toWorld(c, r)  -> [x, y] in metres
//   name, width, height, resolution, origin, canvas
// A marker at map point (x, y) goes into .sheet at left c/width, top r/height.
//
// With --phone-pose the page also shows where the phone is (showPhone, below).

(async () => {
  const el = (id) => document.getElementById(id);
  const ASK_SCAN_MS = 2000;

  // The map to show: the newest made from a phone scan (/api/scan, with --phone-scan),
  // else the one medbot started with (/api/map, --map). null when there is none.
  async function fetchMap() {
    let map = null;
    try {
      const r = await fetch("/api/scan");
      if (r.ok) map = ((await r.json()).scan || {}).map || null;
    } catch { /* an older medbot: no scans */ }
    try {
      if (!map) {
        const r = await fetch("/api/map");
        if (!r.ok) return null;
        map = (await r.json()).map;
      }
      if (!map) return null;
      // The server has sorted each cell as map_server does: 2 in the way, 1 floor seen,
      // 0 not seen. The page does not read the picture's pixels itself: some browsers
      // add noise to that, and the grey for "not seen" is close to a threshold.
      const r = await fetch(map.cells);
      if (!r.ok) return null;
      const kind = new Uint8Array(await r.arrayBuffer());
      return kind.length === map.width * map.height ? { map, kind } : null;
    } catch { return null; }
  }

  let map, kind, width, height, resolution, origin, facts = "";
  const toPixel = (x, y) => [(x - origin[0]) / resolution, height - (y - origin[1]) / resolution];
  const toWorld = (c, r) => [origin[0] + c * resolution, origin[1] + (height - r) * resolution];

  const canvas = el("map-canvas");
  const ctx = canvas.getContext("2d");
  const css = getComputedStyle(document.documentElement);
  const colours = ["--map-unseen", "--map-floor", "--map-wall"].map((name) => {
    const hex = css.getPropertyValue(name).trim().slice(1);
    return [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
  });

  // Painted in the page's colours, at the size it has on the screen. Drawn smaller
  // than the map, several cells share one dot: a wall among them wins, then floor.
  // So a wall one cell thick does not vanish on a small screen.
  function paint() {
    if (!kind) return;
    const box = canvas.getBoundingClientRect();
    const w = Math.max(1, Math.min(width, Math.round(box.width * devicePixelRatio)));
    const h = Math.max(1, Math.min(height, Math.round((w * height) / width)));
    if (canvas.width === w && canvas.height === h && canvas.dataset.painted) return;
    const dots = new Uint8Array(w * h);
    for (let r = 0; r < height; r++) {
      const row = Math.floor((r * h) / height) * w;
      for (let c = 0; c < width; c++) {
        const k = kind[r * width + c], at = row + Math.floor((c * w) / width);
        if (k > dots[at]) dots[at] = k;
      }
    }
    const out = new ImageData(w, h);
    for (let i = 0; i < dots.length; i++) out.data.set(colours[dots[i]], 4 * i), (out.data[4 * i + 3] = 255);
    canvas.width = w; canvas.height = h;
    ctx.putImageData(out, 0, 0);
    canvas.dataset.painted = "1";
  }

  const section = el("map");
  const main = section.parentElement;

  // Draw a map: the first, or a new one from the phone in place of the old (same canvas, same marks).
  function show(next) {
    ({ map, kind } = next);
    ({ width, height, resolution, origin } = map);

    // The box keeps a shape near the camera's; a long thin map sits inside it whole.
    const ratio = width / height;
    main.style.setProperty("--map-ratio", ratio);
    main.style.setProperty("--map-shape", Math.min(1.6, Math.max(0.7, ratio)));

    // A scale bar: a round length, at most a quarter of the map's width.
    const metres = width * resolution;
    const bar = [50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1].find((m) => m <= metres / 4) || 0.1;
    el("map-scale").style.width = "calc(" + (100 * bar) / metres + "% - 2px)";
    el("map-scale").dataset.label = bar >= 1 ? bar + " m" : bar * 100 + " cm";

    const size = metres.toFixed(1) + " × " + (height * resolution).toFixed(1) + " m";
    const cell = resolution >= 1 ? resolution + " m" : +(resolution * 100).toFixed(1) + " cm";
    facts = [map.display_name || map.name, size, cell + " cells"].join("  ·  ");
    el("map-facts").textContent = facts;

    main.classList.add("has-map");
    section.hidden = false;
    delete canvas.dataset.painted;
    paint();
    // In place: showPhone holds this object.
    window.medbotMap = Object.assign(window.medbotMap || {}, { name: map.name, version: map.version || 0, width, height, resolution, origin, toPixel, toWorld, canvas });
    window.dispatchEvent(new CustomEvent("medbot-map"));
  }

  // Under the pointer: where that is, in the map's metres.
  const sign = (v) => (v < 0 ? "−" : "") + Math.abs(v).toFixed(2);
  canvas.addEventListener("pointermove", (e) => {
    if (!map) return;
    const box = canvas.getBoundingClientRect();
    const [x, y] = toWorld(((e.clientX - box.left) / box.width) * width, ((e.clientY - box.top) / box.height) * height);
    el("map-facts").textContent = facts + "  ·  x " + sign(x) + " m, y " + sign(y) + " m";
  });
  canvas.addEventListener("pointerleave", () => { el("map-facts").textContent = facts; });
  new ResizeObserver(paint).observe(canvas);

  let phoneShown = false;
  const first = await fetchMap();
  if (first) { show(first); phoneShown = true; showPhone(window.medbotMap, section); }

  // A map made from the phone's scan (--phone-scan): /api/scan's version goes up, and the
  // page draws the new map with no reload. Without --phone-scan, one question and no more.
  async function watch() {
    try {
      const r = await fetch("/api/scan");
      if (!r.ok) return;
      const scan = (await r.json()).scan;
      if (!scan) return;
      const version = scan.map ? scan.map.version : 0;
      if (version && version !== (map && map.version)) {
        const next = await fetchMap();
        if (next) {
          show(next);
          if (!phoneShown) { phoneShown = true; showPhone(window.medbotMap, section); }
        }
      }
    } catch { /* medbot restarts: ask again */ }
    setTimeout(watch, ASK_SCAN_MS);
  }
  watch();
})();

// The phone's position on the map. Only when medbot runs with --phone-pose: without
// it, one question to /api/pose and nothing more.
//
// The page asks /api/pose 15 times a second and moves the marker toward each answer on
// every frame, so it moves smoothly. Asking, not a second socket: the answer goes
// through the same guard as every other route, and a lost answer costs 1/15 s.
// The alignment maths is in the server (phonepose.py). The page only draws map poses.
//
// Who placed the phone on the map (phone.placed_by): "place", by itself, when the map was made
// from a scan in our app and the phone has loaded that saved place; "operator", with "The phone
// is here"; or nobody yet, and phone.not_placed_why says why. The status line says which.
async function showPhone(map, section) {
  const el = (id) => document.getElementById(id);
  const ASK_MS = 66, QUIET_MS = 1000, TRAIL_STEP_M = 0.05, TRAIL_MAX = 4000, JUMP_M = 1.5;
  const WHY = {
    "limited:initializing": "the phone is still starting",
    "limited:excessive_motion": "the phone moves too fast",
    "limited:insufficient_features": "too little to see (dark, or plain surfaces)",
    "limited:relocalizing": "the phone is finding its place again",
    "not_available": "the phone has lost its place",
  };
  // Why the phone is not placed by itself, and what to do (phonepose.py, WHY_...).
  const NOT_PLACED = {
    place_not_found: 'The phone has not found the saved place yet: press Load saved place in the app and look around. Or press "The phone is here".',
    scan_not_in_saved_place: 'This map was scanned without a saved place, so the phone cannot place itself. Press "The phone is here".',
    other_place: 'The phone is in another saved place than this map: load the right place in the app, or press "The phone is here".',
    place_frame_unusable: 'This map cannot place the phone by itself. Press "The phone is here".',
  };
  const BY = { place: "placed by itself from the saved place", operator: "placed by the operator" };
  let first;
  try {
    const r = await fetch("/api/pose");
    if (!r.ok) return;
    first = (await r.json()).phone;
  } catch { return; }
  if (!first) return;

  const sheet = map.canvas.parentElement;
  const marks = el("map-marks"), marker = el("pose-marker"), ghost = el("pose-ghost");
  const said = el("pose-said"), here = el("pose-here"), clearTrail = el("pose-trail-clear"), auto = el("pose-auto");
  marks.setAttribute("viewBox", "0 0 " + map.width + " " + map.height);
  marks.removeAttribute("hidden");
  el("pose").hidden = false;
  el("pose-key").hidden = false;
  section.parentElement.classList.add("has-pose");

  let phone = first, heardAt = performance.now(), answered = true;
  let shown = null;                 // the pose the marker is drawn at, on its way to phone.pose
  let trail = [], trailKey = "";    // map points; null starts a new line. The key: session + alignment
  let placing = null;               // null, or { at: [x, y] | null, heading, down: [clientX, clientY] | null }
  let note = null;                  // { text, until }: an answer to the operator, shown for a few seconds

  const show = (node, on) => node.toggleAttribute("hidden", !on);  // SVG has no .hidden of its own
  const place = (node, x, y, heading) => {
    const [c, r] = map.toPixel(x, y);
    // The map's y goes up and the screen's goes down: a left turn on the map is a turn against the clock here.
    node.style.transform = "translate(" + (c / map.width) * sheet.clientWidth + "px," + (r / map.height) * sheet.clientHeight + "px) rotate(" + -heading + "rad)";
  };
  const worldAt = (e) => {
    const box = sheet.getBoundingClientRect();
    return map.toWorld(((e.clientX - box.left) / box.width) * map.width, ((e.clientY - box.top) / box.height) * map.height);
  };

  function drawTrail() {
    let d = "", pen = false;
    for (const p of trail) {
      if (!p) { pen = false; continue; }
      const [c, r] = map.toPixel(p[0], p[1]);
      d += (pen ? "L" : "M") + c.toFixed(1) + " " + r.toFixed(1);
      pen = true;
    }
    el("pose-trail").setAttribute("d", d);
    clearTrail.disabled = trail.length < 2;
  }

  function words() {
    const now = performance.now();
    const age = phone.age == null ? null : phone.age + (now - heardAt) / 1000;
    const state = !answered ? "stale" : phone.state === "ok" && age > phone.stale_after ? "stale" : phone.state;
    const needs = !phone.aligned && state !== "waiting";
    let text, kind = state;
    if (placing) {
      text = placing.at ? "Now drag or click toward where the phone looks." : "Click the phone's place on the map. Esc cancels.";
      kind = "ask";
    } else if (note && now < note.until) {
      text = note.text; kind = "error";
    } else if (!answered) {
      text = "No position: medbot does not answer.";
    } else if (state === "waiting") {
      text = "No position from the phone yet. medbot listens on UDP " + phone.listening + ".";
    } else if (state === "stale") {
      text = "No position for " + Math.max(1, Math.round(age)) + " s. The marker shows the last one.";
      if (needs) text = "No position for " + Math.max(1, Math.round(age)) + " s.";
    } else if (state === "limited" && phone.track === "limited:relocalizing" && phone.not_placed_why === "place_not_found") {
      text = "";  // the sentence about the saved place, below, says it all
    } else if (state === "limited") {
      text = "Tracking limited: " + (WHY[phone.track] || phone.track) + ".";
      if (BY[phone.placed_by]) text += " " + BY[phone.placed_by][0].toUpperCase() + BY[phone.placed_by].slice(1) + ".";
    } else {
      text = "Tracking well";
      if (BY[phone.placed_by]) text += " · " + BY[phone.placed_by];
      const ahead = phone.front != null ? phone.front : phone.ahead_m;  // the old single number, or the nearest sector
      if (phone.aligned) text += ahead == null ? " · no reading ahead" : " · " + ahead.toFixed(1) + " m to the nearest thing ahead";
      text += ".";
    }
    if (!placing && !(note && now < note.until) && needs && state !== "stale") text = (text ? text + " " : "") + (NOT_PLACED[phone.not_placed_why] || 'Needs "The phone is here".');
    if (!placing && state === "ok" && phone.aligned && shown && offMap(shown)) {
      text = phone.placed_by === "place"
        ? 'Tracking well, but the position is off the map: the map may be of another place. Press "The phone is here".'
        : 'Tracking well, but the position is off the map. Set "The phone is here" again.';
    }
    if (said.textContent !== text) said.textContent = text;
    const cls = "said " + kind;
    if (said.className !== cls) said.className = cls;
    const pf = phone.place;
    const paths = phone.paths || [];
    said.title = [phone.device, phone.rate + " poses/s", paths.length > 1 ? paths.length + " paths" : "", "lost " + phone.lost, phone.session ? "session " + phone.session.slice(0, 8) : "",
      phone.map === "relocalized" ? "in the saved place" : "", pf && pf.problem ? "map: " + pf.problem : ""].filter(Boolean).join(" · ");
    // Back from the operator's place to the saved place: only when the map has one the phone can use.
    auto.hidden = !(phone.placed_by === "operator" && pf && pf.usable) || !!placing;
    here.classList.toggle("wanted", needs && !placing && state === "ok");
    const label = placing ? "Cancel" : "The phone is here";
    if (here.textContent !== label) here.textContent = label;
    return state;
  }
  const offMap = (p) => { const [c, r] = map.toPixel(p.x, p.y); return c < 0 || r < 0 || c > map.width || r > map.height; };

  // Every frame: move the marker part of the way to the newest answer.
  let last = performance.now();
  function frame(now) {
    const dt = Math.min(0.25, (now - last) / 1000); last = now;
    const state = words();
    const want = phone.pose;
    if (!want) { shown = null; show(marker, false); el("pose-front").setAttribute("d", ""); }
    else {
      if (!shown || Math.hypot(want.x - shown.x, want.y - shown.y) > JUMP_M) shown = { ...want };
      const k = 1 - Math.exp(-dt / 0.07);
      shown.x += (want.x - shown.x) * k;
      shown.y += (want.y - shown.y) * k;
      shown.heading += Math.atan2(Math.sin(want.heading - shown.heading), Math.cos(want.heading - shown.heading)) * k;
      place(marker, shown.x, shown.y, shown.heading);
      const cls = "marker" + (state === "ok" ? "" : " " + (state === "limited" ? "limited" : "stale"));
      if (marker.getAttribute("class") !== cls) marker.setAttribute("class", cls);
      show(marker, true);
      // To the nearest thing ahead: a dotted line of that length with a bar at its end. Not when the position is old.
      let d = "";
      const front = phone.front != null ? phone.front : phone.ahead_m;
      if (front != null && state !== "stale") {
        const ux = Math.cos(shown.heading), uy = Math.sin(shown.heading), bar = 0.15;
        const [c0, r0] = map.toPixel(shown.x + ux * 0.25, shown.y + uy * 0.25);
        const ex = shown.x + ux * Math.max(0.25, front), ey = shown.y + uy * Math.max(0.25, front);
        const [c1, r1] = map.toPixel(ex, ey), [c2, r2] = map.toPixel(ex - uy * bar, ey + ux * bar), [c3, r3] = map.toPixel(ex + uy * bar, ey - ux * bar);
        d = "M" + c0.toFixed(1) + " " + r0.toFixed(1) + "L" + c1.toFixed(1) + " " + r1.toFixed(1) + "M" + c2.toFixed(1) + " " + r2.toFixed(1) + "L" + c3.toFixed(1) + " " + r3.toFixed(1);
      }
      if (el("pose-front").getAttribute("d") !== d) el("pose-front").setAttribute("d", d);
    }
    requestAnimationFrame(frame);
  }

  function take(next) {
    phone = next; heardAt = performance.now(); answered = true;
    const a = phone.alignment;
    const key = phone.session + "|" + (a ? [a.theta, a.x, a.y].join(",") : "");
    if (key !== trailKey) { trailKey = key; trail = []; shown = null; drawTrail(); }  // a new session or alignment: the old trail is in another frame
    const p = phone.pose;
    if (!p || phone.state === "stale" || phone.state === "waiting") return;
    const tail = trail[trail.length - 1];
    const gap = tail ? Math.hypot(p.x - tail[0], p.y - tail[1]) : Infinity;
    if (gap < TRAIL_STEP_M) return;
    if (tail && gap > JUMP_M) trail.push(null);  // a jump is not a walk: no line across it
    trail.push([p.x, p.y]);
    if (trail.length > TRAIL_MAX) trail.splice(0, trail.length - TRAIL_MAX);
    drawTrail();
  }

  async function ask() {
    try {
      const r = await fetch("/api/pose");
      if (r.ok) { const body = await r.json(); if (body.phone) take(body.phone); }
    } catch { /* counted by the timer below */ }
    setTimeout(ask, ASK_MS);
  }
  setInterval(() => { if (performance.now() - heardAt > QUIET_MS) answered = false; }, 250);

  // --- "The phone is here": click the place, then drag or click toward where it looks ---

  function stopPlacing() { placing = null; show(ghost, false); sheet.classList.remove("placing"); }
  function aim(e) {
    const [x, y] = worldAt(e);
    placing.heading = Math.atan2(y - placing.at[1], x - placing.at[0]);
    place(ghost, placing.at[0], placing.at[1], placing.heading);
  }
  const far = (e, px) => placing.down && Math.hypot(e.clientX - placing.down[0], e.clientY - placing.down[1]) > px;

  async function commit() {
    const [x, y] = placing.at, heading = placing.heading;
    stopPlacing();
    try {
      const r = await fetch("/api/pose/alignment", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ x, y, heading, session: phone.session }) });
      const body = await r.json().catch(() => ({}));
      if (r.ok && body.phone) take(body.phone);
      else note = { text: "Not set: " + (body.detail || "the server answered " + r.status), until: performance.now() + 5000 };
    } catch { note = { text: "Not set: medbot does not answer.", until: performance.now() + 5000 }; }
  }

  here.addEventListener("click", () => {
    here.blur();
    if (placing) return stopPlacing();
    note = null;
    placing = { at: null, heading: 0, down: null };
    sheet.classList.add("placing");
  });
  sheet.addEventListener("pointerdown", (e) => {
    if (!placing || e.button > 0) return;
    e.preventDefault();
    sheet.setPointerCapture(e.pointerId);
    placing.down = [e.clientX, e.clientY];
    if (placing.at) return;                    // the second press: it aims
    placing.at = worldAt(e);
    placing.first = true;
    place(ghost, placing.at[0], placing.at[1], 0);
    show(ghost, true);
  });
  sheet.addEventListener("pointermove", (e) => {
    if (!placing || !placing.at) return;
    if (placing.first && !far(e, 8)) return;   // still on the place itself: no direction yet
    aim(e);
  });
  sheet.addEventListener("pointerup", (e) => {
    if (!placing || !placing.at || !placing.down) return;
    if (placing.first) {
      placing.first = false;
      if (far(e, 12)) { aim(e); commit(); }    // pressed on the place and dragged: done in one move
      else placing.down = null;                // a click: the next click gives the direction
      return;
    }
    const [c0, r0] = map.toPixel(placing.at[0], placing.at[1]), [x, y] = worldAt(e), [c1, r1] = map.toPixel(x, y);
    if (Math.hypot(c1 - c0, r1 - r0) * (sheet.clientWidth / map.width) < 8) { placing.down = null; return; }  // on the place again: no direction in that
    aim(e); commit();
  });
  sheet.addEventListener("pointercancel", () => { if (placing) stopPlacing(); });
  document.addEventListener("keydown", (e) => { if (e.code === "Escape" && placing) stopPlacing(); });

  clearTrail.addEventListener("click", () => { clearTrail.blur(); trail = []; drawTrail(); });
  auto.addEventListener("click", async () => {
    auto.blur();
    try {
      const r = await fetch("/api/pose/alignment", { method: "DELETE" });
      const body = await r.json().catch(() => ({}));
      if (r.ok && body.phone) take(body.phone);
      else note = { text: "Not changed: " + (body.detail || "the server answered " + r.status), until: performance.now() + 5000 };
    } catch { note = { text: "Not changed: medbot does not answer.", until: performance.now() + 5000 }; }
  });

  // A new map from the phone's scan (see above): its own cells, and the trail was drawn on the old one.
  window.addEventListener("medbot-map", () => {
    marks.setAttribute("viewBox", "0 0 " + map.width + " " + map.height);
    trail = []; shown = null; drawTrail();
  });

  take(first);
  ask();
  requestAnimationFrame(frame);
}
