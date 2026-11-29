// The way ahead of the robot (GET /api/ahead, nav/watch.py): a small fan of the
// phone's sectors seen from above, the red "obstacle 0.4 m ahead" warning, and
// whether a person is ahead. The Drive page and the panel's walk block both use it.
//
// The fan: the robot's body, forward up; one wedge per sector, from the phone,
// as far as the nearest thing in it (drawn to 2 m at most). Green: clear past
// the slow distance. Amber: inside it, the robot slows. Red: inside the stop
// distance, the robot stands. Grey: the phone does not see that sector now.

const PX_PER_M = 36, SHOW_M = 2.0;
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};
const put = (n, text) => { if (n.textContent !== text) n.textContent = text; };

// brief: the panel's menu. One short line (blocked ahead, the ultrasound's distance) and no notes; the Drive page says all of it.
export function createAhead({ brief = false } = {}) {
  const node = el("div", "ahead");
  // Made by the HTML parser, which puts <svg> and what is in it in the SVG namespace.
  const holder = document.createElement("div");
  holder.innerHTML = '<svg class="ahead__fan" viewBox="-52 -78 104 94" role="img" aria-label="What the phone sees ahead of the robot">' +
    '<g></g><rect class="ahead__body"/></svg>';
  const fan = holder.firstElementChild;
  const wedges = fan.querySelector("g"), body = fan.querySelector("rect");
  const warn = el("p", "ahead__warn");
  warn.setAttribute("role", "alert");
  const person = el("p", "ahead__person", "A person is ahead");
  const line = el("p", "ahead__line");
  const note = el("p", "ahead__note");
  node.append(fan, warn, person, line, note);
  let drawn = "";

  function update(a) {
    node.hidden = !a || (!a.phone && a.ultrasound_m == null);
    if (node.hidden) return;
    // The body: 0.61 x 0.37 m, the robot's centre at (0, 0); the phone at its mount.
    const L = 0.61 * PX_PER_M, W = 0.37 * PX_PER_M;
    body.setAttribute("x", (-W / 2).toFixed(1)); body.setAttribute("y", (-L / 2).toFixed(1));
    body.setAttribute("width", W.toFixed(1)); body.setAttribute("height", L.toFixed(1)); body.setAttribute("rx", "4");
    const m = a.mount || { forward_m: 0, left_m: 0, look: 0 };
    const ox = -m.left_m * PX_PER_M, oy = -m.forward_m * PX_PER_M;
    const key = JSON.stringify([a.sectors, m]);
    if (key !== drawn) {
      drawn = key;
      let paths = "";
      for (const s of a.sectors || []) {
        const r = Math.min(SHOW_M, s.r == null ? SHOW_M : s.r) * PX_PER_M;
        const t0 = s.b + m.look - s.hw, t1 = s.b + m.look + s.hw;
        const p = (t) => [ox - Math.sin(t) * r, oy - Math.cos(t) * r];
        const [x0, y0] = p(t1), [x1, y1] = p(t0);  // left edge first: the arc runs clockwise on the screen
        const d = "M" + ox.toFixed(1) + " " + oy.toFixed(1) + "L" + x0.toFixed(1) + " " + y0.toFixed(1) +
          "A" + r.toFixed(1) + " " + r.toFixed(1) + " 0 0 1 " + x1.toFixed(1) + " " + y1.toFixed(1) + "Z";
        const colour = ["green", "amber", "red", "grey"].includes(s.colour) ? s.colour : "grey";
        paths += '<path class="ahead__wedge is-' + colour + '" d="' + d + '"/>';
        if (s.obstacle && s.r != null && s.r <= SHOW_M) {
          paths += '<path class="ahead__edge is-' + colour + '" d="M' + x0.toFixed(1) + " " + y0.toFixed(1) + "A" + r.toFixed(1) + " " + r.toFixed(1) + " 0 0 1 " + x1.toFixed(1) + " " + y1.toFixed(1) + '"/>';
        }
      }
      wedges.innerHTML = paths;
    }
    fan.classList.toggle("is-unseen", !a.seen);
    warn.hidden = !a.warning;
    if (a.warning) put(warn, a.warning[0].toUpperCase() + a.warning.slice(1));
    person.hidden = !a.person;
    let words;
    if (!a.seen) words = "No reading ahead: " + (a.why || "the phone sends none") + ".";
    else if (a.stop) words = "A walk would stand still here.";
    else words = "Stop under " + a.stop_m.toFixed(1) + " m, slow under " + a.slow_m.toFixed(1) + " m" + (a.person ? " (doubled: a person)" : "") + ".";
    if (a.ultrasound_m != null) words += " Ultrasound: " + a.ultrasound_m.toFixed(2) + " m.";
    if (brief) words = [a.seen && a.stop ? "Blocked ahead" : "", a.ultrasound_m != null ? "Ultrasound " + a.ultrasound_m.toFixed(2) + " m" : ""].filter(Boolean).join(" · ");
    put(line, words);
    line.hidden = !words;
    const pw = a.people;
    let n = "";
    if (pw && pw.why && pw.why.startsWith("no person detector")) n = "Person check off: " + pw.why.replace(/^no person detector: /, "") + ". The rest of the check runs.";
    else if (pw && !pw.on) n = "Person check: runs during a walk.";
    if (a.teleop_guard) n = (n ? n + " " : "") + "Teleop guard on: driving forward slows and stops too.";
    if (brief) n = pw && pw.why && pw.why.startsWith("no person detector") ? "Person check off" : "";
    put(note, n);
    note.hidden = !n;
  }
  return { node, update };
}

// Asks /api/ahead about 5 times a second while `want()` says yes. `take` gets the answer, or null.
export function pollAhead(take, want = () => true, everyMs = 200) {
  async function ask() {
    if (want() && !document.hidden) {
      try {
        const r = await fetch("/api/ahead");
        take(r.ok ? await r.json() : null);
      } catch { take(null); }
    }
    setTimeout(ask, everyMs);
  }
  ask();
}

// The Drive page: a <section id="ahead"> under STOP.
const here = document.getElementById("ahead");
if (here) {
  const w = createAhead();
  here.append(w.node);
  pollAhead((a) => { w.update(a); here.hidden = w.node.hidden; });
}
