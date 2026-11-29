// The robot's own odometry on the map (medbot --robot-odom, nav/odom.py). Only with that option:
// without it, one question to /api/pose and nothing more. Its own file, so the drive page's
// other code stays as it is: it uses window.medbotMap (map.js) and the elements with id robot-*.
//
// A second marker with its own trail and one status line. The odom frame starts where the robot
// stood up, so the robot is placed on the map by the operator ("The robot is here": click the
// place, then toward where it faces), or from the phone when the phone is placed and fixed on the
// robot ("From the phone"). The maths is in the server; the page only draws map poses.
(async () => {
  const el = (id) => document.getElementById(id);
  const ASK_MS = 100, QUIET_MS = 1000, TRAIL_STEP_M = 0.05, TRAIL_MAX = 4000, JUMP_M = 1.5;
  for (let i = 0; i < 100 && !window.medbotMap; i++) await new Promise((r) => setTimeout(r, 100));
  const map = window.medbotMap;
  if (!map) return;
  let robot, phoneOn;
  try {
    const r = await fetch("/api/pose");
    if (!r.ok) return;
    const body = await r.json();
    robot = body.robot; phoneOn = !!body.phone;
  } catch { return; }
  if (!robot) return;

  const sheet = map.canvas.parentElement;
  const marks = el("map-marks"), marker = el("robot-marker"), ghost = el("robot-ghost");
  const said = el("robot-said"), here = el("robot-here"), fromPhone = el("robot-from-phone"), clearTrail = el("robot-trail-clear");
  if (!marks.getAttribute("viewBox")) marks.setAttribute("viewBox", "0 0 " + map.width + " " + map.height);
  marks.removeAttribute("hidden");
  el("robot-where").hidden = false;
  const key = document.querySelector("#map .key");  // the map's key gets one more entry
  if (key) { const s = document.createElement("span"); const dot = document.createElement("i"); dot.className = "robot"; s.append(dot, "the robot (odometry)"); key.append(s); }
  fromPhone.hidden = !phoneOn;
  sheet.closest("main").classList.add("has-pose");

  let heardAt = performance.now(), answered = true, shown = null, trail = [], trailKey = "", placing = null, note = null;
  const show = (node, on) => node.toggleAttribute("hidden", !on);
  const place = (node, x, y, heading) => {
    const [c, r] = map.toPixel(x, y);
    node.style.transform = "translate(" + (c / map.width) * sheet.clientWidth + "px," + (r / map.height) * sheet.clientHeight + "px) rotate(" + -heading + "rad)";
  };
  const worldAt = (e) => {
    const box = sheet.getBoundingClientRect();
    return map.toWorld(((e.clientX - box.left) / box.width) * map.width, ((e.clientY - box.top) / box.height) * map.height);
  };
  const BY = { operator: "placed by the operator", phone: "placed from the phone" };

  function words() {
    const now = performance.now();
    const age = robot.age == null ? null : robot.age + (now - heardAt) / 1000;
    const state = !answered ? "stale" : robot.state === "fresh" && age > robot.stale_after ? "stale" : robot.state;
    let text, kind = state === "fresh" ? "ok" : state === "none" ? "waiting" : "stale";
    const ended = robot.ended ? " " + robot.ended[0].toUpperCase() + robot.ended.slice(1) + "." : "";
    if (placing) {
      text = placing.at ? "Now click toward where the robot faces." : "Click the robot's place on the map. Esc cancels.";
      kind = "ask";
    } else if (note && now < note.until) {
      text = note.text; kind = "error";
    } else if (!answered) {
      text = "Robot: no answer from medbot.";
    } else if (state === "none") {
      text = "Robot: no odometry yet." + ended;
    } else if (state === "stale") {
      text = "Robot: no odometry for " + Math.max(1, Math.round(age)) + " s." + ended;
    } else if (!robot.standing) {
      text = "Robot: lying. Its odometry starts when it stands up.";
    } else if (!robot.pose) {
      text = "Robot: odometry at " + Math.round(robot.rate) + "/s. " + (robot.dropped_why ? robot.dropped_why[0].toUpperCase() + robot.dropped_why.slice(1) + ". " : "") +
        'Needs "The robot is here"' + (phoneOn ? ' or "From the phone".' : ".");
    } else {
      text = "Robot: odometry · " + BY[robot.placed_by] + (robot.scale !== 1 ? " · scale " + robot.scale : "") + (robot.us == null ? "" : " · ultrasound " + robot.us.toFixed(2) + " m") + ".";
    }
    if (said.textContent !== text) said.textContent = text;
    const cls = "said robot " + kind;
    if (said.className !== cls) said.className = cls;
    said.title = [robot.source && "from " + robot.source, robot.rate + " odometry/s", "x " + robot.x + " y " + robot.y + " yaw " + robot.yaw + " (odom frame)",
      "stand-ups " + robot.stand_ups, robot.invalid ? robot.invalid + " broken lines" : ""].filter(Boolean).join(" · ");
    const label = placing ? "Cancel" : "The robot is here";
    if (here.textContent !== label) here.textContent = label;
    here.classList.toggle("wanted", !placing && state === "fresh" && robot.standing && !robot.pose);
    return state;
  }

  function drawTrail() {
    let d = "", pen = false;
    for (const p of trail) {
      if (!p) { pen = false; continue; }
      const [c, r] = map.toPixel(p[0], p[1]);
      d += (pen ? "L" : "M") + c.toFixed(1) + " " + r.toFixed(1);
      pen = true;
    }
    el("robot-trail").setAttribute("d", d);
    clearTrail.disabled = trail.length < 2;
  }

  let last = performance.now();
  function frame(now) {
    const dt = Math.min(0.25, (now - last) / 1000); last = now;
    const state = words();
    const want = robot.pose;
    if (!want) { shown = null; show(marker, false); }
    else {
      if (!shown || Math.hypot(want.x - shown.x, want.y - shown.y) > JUMP_M) shown = { ...want };
      const k = 1 - Math.exp(-dt / 0.1);
      shown.x += (want.x - shown.x) * k;
      shown.y += (want.y - shown.y) * k;
      shown.heading += Math.atan2(Math.sin(want.heading - shown.heading), Math.cos(want.heading - shown.heading)) * k;
      place(marker, shown.x, shown.y, shown.heading);
      const cls = "marker robot" + (state === "fresh" ? "" : " stale");
      if (marker.getAttribute("class") !== cls) marker.setAttribute("class", cls);
      show(marker, true);
    }
    requestAnimationFrame(frame);
  }

  function take(next) {
    robot = next; heardAt = performance.now(); answered = true;
    const a = robot.alignment;
    const key = robot.stand_ups + "|" + (a ? [a.theta, a.x, a.y].join(",") : "");
    if (key !== trailKey) { trailKey = key; trail = []; shown = null; drawTrail(); }  // a new frame: the old trail is in another
    const p = robot.pose;
    if (!p || robot.state !== "fresh") return;
    const tail = trail[trail.length - 1];
    const gap = tail ? Math.hypot(p.x - tail[0], p.y - tail[1]) : Infinity;
    if (gap < TRAIL_STEP_M) return;
    if (tail && gap > JUMP_M) trail.push(null);
    trail.push([p.x, p.y]);
    if (trail.length > TRAIL_MAX) trail.splice(0, trail.length - TRAIL_MAX);
    drawTrail();
  }

  async function ask() {
    try {
      const r = await fetch("/api/pose");
      if (r.ok) { const body = await r.json(); if (body.robot) take(body.robot); phoneOn = !!body.phone; fromPhone.hidden = !phoneOn; }
    } catch { /* counted by the timer below */ }
    setTimeout(ask, ASK_MS);
  }
  setInterval(() => { if (performance.now() - heardAt > QUIET_MS) answered = false; }, 250);

  async function send(method, url, body, verb) {
    try {
      const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
      const answer = await r.json().catch(() => ({}));
      if (r.ok && answer.robot) take(answer.robot);
      else note = { text: verb + ": " + (answer.detail || "the server answered " + r.status), until: performance.now() + 5000 };
    } catch { note = { text: verb + ": medbot does not answer.", until: performance.now() + 5000 }; }
  }

  // "The robot is here": click its place, then click (or drag) toward where it faces.
  function stopPlacing() { placing = null; show(ghost, false); sheet.classList.remove("placing"); }
  function aim(e) {
    const [x, y] = worldAt(e);
    placing.heading = Math.atan2(y - placing.at[1], x - placing.at[0]);
    place(ghost, placing.at[0], placing.at[1], placing.heading);
  }
  here.addEventListener("click", () => {
    here.blur();
    if (placing) return stopPlacing();
    if (sheet.classList.contains("placing")) el("pose-here").click();  // the phone was being placed: cancel that first
    note = null;
    placing = { at: null, heading: 0, down: null };
    sheet.classList.add("placing");
  });
  el("pose-here").addEventListener("click", () => { if (placing) stopPlacing(); });  // one placing at a time
  // Capture: while the robot is being placed, the phone's own handlers on the sheet do not see the clicks.
  sheet.addEventListener("pointerdown", (e) => {
    if (!placing || e.button > 0) return;
    e.preventDefault(); e.stopImmediatePropagation();
    sheet.setPointerCapture(e.pointerId);
    placing.down = [e.clientX, e.clientY];
    if (placing.at) return;
    placing.at = worldAt(e);
    placing.first = true;
    place(ghost, placing.at[0], placing.at[1], 0);
    show(ghost, true);
  }, true);
  sheet.addEventListener("pointermove", (e) => {
    if (!placing || !placing.at) return;
    e.stopImmediatePropagation();
    if (placing.first && !(placing.down && Math.hypot(e.clientX - placing.down[0], e.clientY - placing.down[1]) > 8)) return;
    aim(e);
  }, true);
  sheet.addEventListener("pointerup", (e) => {
    if (!placing || !placing.at || !placing.down) return;
    e.stopImmediatePropagation();
    const dragged = Math.hypot(e.clientX - placing.down[0], e.clientY - placing.down[1]) > 12;
    if (placing.first && !dragged) { placing.first = false; placing.down = null; return; }  // a click: the next one gives the direction
    aim(e);
    const [x, y] = placing.at, heading = placing.heading;
    stopPlacing();
    send("POST", "/api/pose/robot/alignment", { x, y, heading }, "Not set");
  }, true);
  document.addEventListener("keydown", (e) => { if (e.code === "Escape" && placing) stopPlacing(); });

  fromPhone.addEventListener("click", () => { fromPhone.blur(); note = null; send("POST", "/api/pose/robot/alignment/phone", null, "Not set from the phone"); });
  clearTrail.addEventListener("click", () => { clearTrail.blur(); trail = []; drawTrail(); });

  take(robot);
  ask();
  requestAnimationFrame(frame);
})();
