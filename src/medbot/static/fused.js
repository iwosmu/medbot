// The robot's one pose on the map: the phone fused with the leg odometry and the IMU (/api/pose's
// "fused" block, nav/fused.py). Only with --phone-pose and --robot-odom together: without them, one
// question to /api/pose and nothing more. Its own file, as robot.js: it uses window.medbotMap (map.js)
// and the elements with id fused-*.
//
// The robot's marker: a dark arrow with a ring of 2 sigma around it (the filter's own uncertainty).
// Its status line says what the pose rests on: the phone, the odometry for a short gap since the
// last good phone fix (a walk goes on slower and stops at the bound), or nothing. The phone's
// drop and the odometry's pentagon stay, quieter. The maths is in the server.
(async () => {
  const el = (id) => document.getElementById(id);
  const ASK_MS = 100, QUIET_MS = 1000, JUMP_M = 1.5;
  for (let i = 0; i < 100 && !window.medbotMap; i++) await new Promise((r) => setTimeout(r, 100));
  const map = window.medbotMap;
  if (!map) return;
  let fused;
  try {
    const r = await fetch("/api/pose");
    if (!r.ok) return;
    fused = (await r.json()).fused;
  } catch { return; }
  if (!fused) return;

  const sheet = map.canvas.parentElement;
  const marks = el("map-marks"), marker = el("fused-marker"), ring = el("fused-ring"), said = el("fused-said");
  if (!marks.getAttribute("viewBox")) marks.setAttribute("viewBox", "0 0 " + map.width + " " + map.height);
  marks.removeAttribute("hidden");
  el("fused-where").hidden = false;
  sheet.classList.add("has-fused");  // the phone's and the odometry's own markers go quieter (style.css)
  const key = document.querySelector("#map .key");
  if (key) { const s = document.createElement("span"); s.innerHTML = '<i class="fused"></i>the robot (fused)'; key.prepend(s); }
  sheet.closest("main").classList.add("has-pose");

  let heardAt = performance.now(), answered = true, shown = null;
  const show = (node, on) => node.toggleAttribute("hidden", !on);
  const place = (node, x, y, heading) => {
    const [c, r] = map.toPixel(x, y);
    node.style.transform = "translate(" + (c / map.width) * sheet.clientWidth + "px," + (r / map.height) * sheet.clientHeight + "px) rotate(" + -heading + "rad)";
  };
  const cm = (m) => Math.round(m * 100);
  const sentence = (t) => (t ? t[0].toUpperCase() + t.slice(1) + "." : "");

  function words() {
    const now = performance.now();
    let text, kind;
    if (!answered) { text = "Robot pose: medbot does not answer."; kind = "stale"; }
    else if (fused.source === "phone") {
      text = "Robot pose: the phone" + (fused.sigma_xy != null ? " · ±" + cm(2 * fused.sigma_xy) + " cm" : "") + ".";
      kind = "ok";
    } else if (fused.source === "odometry") {
      const since = fused.since_phone_s == null ? null : fused.since_phone_s + (now - heardAt) / 1000;
      text = "Robot pose: the odometry, " + (since == null ? "" : since.toFixed(1) + " s and ") + fused.dead_m.toFixed(2) + " m since the last good phone fix" +
        " (at most " + fused.gap_s + " s or " + fused.gap_m + " m; a walk goes at " + Math.round(fused.bridge_speed * 100) + " %). " + sentence(fused.why);
      kind = "limited";
    } else {
      text = "Robot pose: none. " + sentence(fused.why || "no phone fix yet");
      kind = fused.x == null ? "waiting" : "stale";
    }
    if (said.textContent !== text) said.textContent = text;
    const cls = "said fused " + kind;
    if (said.className !== cls) said.className = cls;
    said.title = ["source " + fused.source, fused.sigma_yaw != null ? "heading ±" + Math.round((2 * fused.sigma_yaw * 180) / Math.PI) + "°" : "",
      fused.rejected ? fused.rejected + " phone poses not taken" : "", fused.resets ? "started " + fused.resets + "×" : ""].filter(Boolean).join(" · ");
    return answered ? fused.source : "none";
  }

  let last = performance.now();
  function frame(now) {
    const dt = Math.min(0.25, (now - last) / 1000); last = now;
    const source = words();
    if (fused.x == null) { shown = null; show(marker, false); ring.setAttribute("d", ""); }
    else {
      const want = { x: fused.x, y: fused.y, heading: fused.yaw };
      if (!shown || Math.hypot(want.x - shown.x, want.y - shown.y) > JUMP_M) shown = { ...want };
      const k = 1 - Math.exp(-dt / 0.07);
      shown.x += (want.x - shown.x) * k;
      shown.y += (want.y - shown.y) * k;
      shown.heading += Math.atan2(Math.sin(want.heading - shown.heading), Math.cos(want.heading - shown.heading)) * k;
      place(marker, shown.x, shown.y, shown.heading);
      const cls = "marker fused" + (source === "phone" ? "" : source === "odometry" ? " limited" : " stale");
      if (marker.getAttribute("class") !== cls) marker.setAttribute("class", cls);
      show(marker, true);
      // The ring: 2 sigma, in map cells. Not drawn when the pose is none.
      let d = "";
      if (source !== "none" && fused.sigma_xy != null) {
        const [c, r] = map.toPixel(shown.x, shown.y), rad = Math.max(0.5, (2 * fused.sigma_xy) / map.resolution);
        d = "M" + (c - rad).toFixed(1) + " " + r.toFixed(1) + "a" + rad.toFixed(1) + " " + rad.toFixed(1) + " 0 1 0 " + (2 * rad).toFixed(1) + " 0" +
          "a" + rad.toFixed(1) + " " + rad.toFixed(1) + " 0 1 0 " + (-2 * rad).toFixed(1) + " 0";
      }
      if (ring.getAttribute("d") !== d) ring.setAttribute("d", d);
    }
    requestAnimationFrame(frame);
  }

  async function ask() {
    try {
      const r = await fetch("/api/pose");
      if (r.ok) { const body = await r.json(); if (body.fused) { fused = body.fused; heardAt = performance.now(); answered = true; } }
    } catch { /* counted by the timer below */ }
    setTimeout(ask, ASK_MS);
  }
  setInterval(() => { if (performance.now() - heardAt > QUIET_MS) answered = false; }, 250);

  ask();
  requestAnimationFrame(frame);
})();
