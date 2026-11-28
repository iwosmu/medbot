// The sightings list: each person the spotter saw, with the best pictures it
// kept, the time, and the operator's note. Only when medbot runs with --spot;
// without it, this file changes nothing on the page.
//
// /api/sightings gives, the newest first:
//   { id, start, end, open, people, note,
//     frames: [{ file, t, conf, sharp, boxes: [[x1, y1, x2, y2]] }] }
// Times are seconds since 1970. A box is in parts of the picture, 0 to 1.
// A picture is at /api/sightings/<id>/<file>. While a sighting is open the
// spotter may put a better picture under the same name, so the address gets
// the picture's time added: the browser then loads the new one.
//
// The pictures show what the spotter boxed. A person looks at them and
// decides; the list does not say how anyone is.

(() => {
  const section = document.getElementById("sightings");
  const list = document.getElementById("sightings-list");
  const count = document.getElementById("sightings-count");
  const rows = new Map(); // id -> { el, key }
  const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  function pictures(s) {
    const strip = el("div", "shots");
    // The sharpest, surest picture first: it is the one to look at.
    const frames = [...s.frames].sort((a, b) => b.sharp * b.conf - a.sharp * a.conf);
    for (const f of frames) {
      const a = el("a", "shot");
      a.href = `/api/sightings/${s.id}/${f.file}?t=${f.t}`;
      a.target = "_blank"; a.rel = "noopener";
      a.title = `Open the picture taken at ${clock(f.t)}`;
      const img = el("img");
      img.src = a.href;
      img.alt = `Camera picture at ${clock(f.t)}, ${f.boxes.length} ${f.boxes.length === 1 ? "person" : "people"} boxed`;
      a.append(img);
      for (const [x1, y1, x2, y2] of f.boxes) {
        const box = el("i");
        box.style.cssText = `left:${x1 * 100}%;top:${y1 * 100}%;width:${(x2 - x1) * 100}%;height:${(y2 - y1) * 100}%`;
        a.append(box);
      }
      a.append(el("span", "cap", `${clock(f.t)} · ${Math.round(f.conf * 100)} %`));
      strip.append(a);
    }
    return strip;
  }

  function headline(s) {
    const lasted = Math.max(0, s.end - s.start);
    const who = s.people > 1 ? `up to ${s.people} people` : "1 person";
    return `${clock(s.start)} · ${who} · ${s.open ? "in view now" : lasted < 1 ? "under 1 s" : `${Math.round(lasted)} s in view`}`;
  }

  async function saveNote(id, area, state) {
    state.textContent = "saving…"; state.className = "state";
    try {
      const r = await fetch(`/api/sightings/${id}/note`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: area.value }) });
      if (!r.ok) throw new Error(r.status);
      state.textContent = "note saved";
    } catch {
      state.textContent = "note NOT saved"; state.className = "state error";
    }
  }

  function make(s) {
    const row = el("li", "sighting");
    const head = el("p", "when");
    const shots = el("div");
    const label = el("label", "note-field");
    label.append(el("span", null, "Operator's note"));
    const area = el("textarea");
    area.rows = 2; area.maxLength = 2000; area.value = s.note;
    area.placeholder = "What you see: position, movement, answers, injuries…";
    const state = el("span", "state");
    state.setAttribute("role", "status");
    area.addEventListener("change", () => saveNote(s.id, area, state));
    // Typing in a note must not walk the robot: app.js listens for W, A, S, D on the whole page.
    for (const type of ["keydown", "keyup"]) area.addEventListener(type, (e) => e.stopPropagation());
    label.append(area, state);
    row.append(head, shots, label);
    return { el: row, head, shots, key: "" };
  }

  function draw(all) {
    section.hidden = false;
    count.textContent = all.length ? `${all.length}` : "";
    document.getElementById("sightings-none").hidden = all.length > 0;
    for (const s of all) {
      let row = rows.get(s.id);
      if (!row) {
        row = make(s);
        rows.set(s.id, row);
        // The newest goes on top; the list comes newest first, so an unknown one is newer than those shown.
        const before = [...list.children].find((li) => li.dataset.id < s.id);
        row.el.dataset.id = s.id;
        list.insertBefore(row.el, before || null);
      }
      row.el.classList.toggle("open", s.open);
      const head = headline(s);
      if (row.head.textContent !== head) row.head.textContent = head;
      const key = s.frames.map((f) => f.file + f.t).join();
      if (key !== row.key) { row.key = key; row.shots.replaceChildren(pictures(s)); }
    }
  }

  async function refresh() {
    try {
      const status = (await (await fetch("/api/status")).json()).spotter;
      if (!status || !status.on) { clearInterval(timer); return; } // no --spot: stay out of the way
      draw((await (await fetch("/api/sightings")).json()).sightings);
    } catch { /* the page already says the server is not answering */ }
  }

  const timer = setInterval(refresh, 2000);
  refresh();
})();
