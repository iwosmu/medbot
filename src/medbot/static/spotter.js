// People the spotter found, drawn over the camera picture. Only when medbot
// runs with --spot; without it, this file changes nothing on the page.
//
// /ws/spotter sends one message for each frame the spotter looked at:
//   { t, people: [{ box: [x1, y1, x2, y2], conf }], seen, fps }
// A box is in parts of the picture, 0 to 1, from the top-left corner.
// "seen" is steadier than one frame (see Seen in spotter.py).
//
// The boxes come by another road than the video, so they can be a little
// ahead of or behind the picture. They help a person look; the spotter can
// miss a person and can box something that is not one.

(() => {
  const preview = document.getElementById("preview");
  const pillEl = document.getElementById("spotter");
  const STALE_MS = 1500; // boxes older than this are not shown: they no longer say where anyone is
  let canvas = null, last = null, lastAt = 0, poll = 0;

  function pill(text, kind) {
    pillEl.hidden = false;
    pillEl.textContent = text;
    pillEl.className = "pill " + (kind || "");
  }

  // Where the picture is inside the preview box: the video keeps its shape, so there can be bars.
  function pictureRect() {
    const video = preview.querySelector("video");
    const W = preview.clientWidth, H = preview.clientHeight;
    if (!video || !video.videoWidth) return null;
    const scale = Math.min(W / video.videoWidth, H / video.videoHeight);
    const w = video.videoWidth * scale, h = video.videoHeight * scale;
    return { x: (W - w) / 2, y: (H - h) / 2, w, h };
  }

  function draw() {
    if (!canvas) return;
    const ratio = window.devicePixelRatio || 1;
    const W = preview.clientWidth, H = preview.clientHeight;
    if (canvas.width !== Math.round(W * ratio) || canvas.height !== Math.round(H * ratio)) {
      canvas.width = Math.round(W * ratio); canvas.height = Math.round(H * ratio);
    }
    const g = canvas.getContext("2d");
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, W, H);
    const fresh = last && Date.now() - lastAt < STALE_MS;
    const r = pictureRect();
    if (!fresh) { if (last) pill("spotter: no fresh frames", "bad"); return; }
    if (!r) return;
    g.lineWidth = 3;
    g.font = "600 13px system-ui, sans-serif";
    g.textBaseline = "bottom";
    for (const p of last.people) {
      const [x1, y1, x2, y2] = p.box;
      const x = r.x + x1 * r.w, y = r.y + y1 * r.h, w = (x2 - x1) * r.w, h = (y2 - y1) * r.h;
      g.strokeStyle = "#000"; g.lineWidth = 5; g.strokeRect(x, y, w, h); // a dark edge, so the box shows on a bright picture
      g.strokeStyle = "#ffd60a"; g.lineWidth = 3; g.strokeRect(x, y, w, h);
      const label = `person ${Math.round(p.conf * 100)} %`;
      const tw = g.measureText(label).width + 8;
      const ly = y > 20 ? y : y + 20;
      g.fillStyle = "#ffd60a"; g.fillRect(x - 1.5, ly - 18, tw, 18);
      g.fillStyle = "#000"; g.fillText(label, x + 2.5, ly - 2);
    }
  }

  function show(m) {
    last = m; lastAt = Date.now();
    const n = m.people.length;
    preview.classList.toggle("person", m.seen);
    if (m.seen) pill(n > 1 ? `${n} people seen` : "person seen", "alert");
    else pill("spotter: nobody seen", "ok");
    pillEl.title = `the spotter looks at ${m.fps} frames a second`;
    draw();
  }

  function connect() {
    const ws = new WebSocket(`ws://${location.host}/ws/spotter`);
    ws.onopen = () => {
      if (!canvas) {
        canvas = document.createElement("canvas");
        canvas.className = "boxes";
        canvas.setAttribute("aria-hidden", "true"); // the pill says the same in words
        preview.append(canvas);
        new ResizeObserver(draw).observe(preview);
        setInterval(draw, 500); // clears boxes that went stale
      }
    };
    ws.onmessage = (e) => show(JSON.parse(e.data));
    ws.onclose = (e) => {
      if (e.code === 4404 || e.code === 4403) { clearInterval(poll); return; } // no --spot: stay out of the way
      last = null; preview.classList.remove("person"); draw();
      setTimeout(connect, 2000);
    };
  }

  // The reason, when the spotter is on but sends nothing (no model, the camera not open yet).
  async function reason() {
    try {
      const s = (await (await fetch("/api/status")).json()).spotter;
      if (s && !s.on) clearInterval(poll);
      if (s && s.on && !s.ok) { pill(`spotter: ${s.detail}`, "bad"); preview.classList.remove("person"); }
    } catch { /* the page already says the server is not answering */ }
  }

  connect();
  reason();
  poll = setInterval(reason, 2000);
})();
