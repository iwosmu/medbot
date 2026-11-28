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

(async () => {
  const el = (id) => document.getElementById(id);
  let map;
  try {
    const r = await fetch("/api/map");
    if (!r.ok) return;
    map = (await r.json()).map;
  } catch { return; }
  if (!map) return;

  const { width, height, resolution, origin } = map;
  const toPixel = (x, y) => [(x - origin[0]) / resolution, height - (y - origin[1]) / resolution];
  const toWorld = (c, r) => [origin[0] + c * resolution, origin[1] + (height - r) * resolution];

  // The server has sorted each cell as map_server does: 2 in the way, 1 floor seen,
  // 0 not seen. The page does not read the picture's pixels itself: some browsers
  // add noise to that, and the grey for "not seen" is close to a threshold.
  let kind;
  try {
    const r = await fetch(map.cells);
    if (!r.ok) return;
    kind = new Uint8Array(await r.arrayBuffer());
  } catch { return; }
  if (kind.length !== width * height) return;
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

  // The box keeps a shape near the camera's; a long thin map sits inside it whole.
  const ratio = width / height;
  const section = el("map");
  const main = section.parentElement;
  main.style.setProperty("--map-ratio", ratio);
  main.style.setProperty("--map-shape", Math.min(1.6, Math.max(0.7, ratio)));

  // A scale bar: a round length, at most a quarter of the map's width.
  const metres = width * resolution;
  const bar = [50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1].find((m) => m <= metres / 4) || 0.1;
  el("map-scale").style.width = "calc(" + (100 * bar) / metres + "% - 2px)";
  el("map-scale").dataset.label = bar >= 1 ? bar + " m" : bar * 100 + " cm";

  const size = metres.toFixed(1) + " × " + (height * resolution).toFixed(1) + " m";
  const cell = resolution >= 1 ? resolution + " m" : +(resolution * 100).toFixed(1) + " cm";
  const facts = [map.name, size, cell + " cells"].join("  ·  ");
  el("map-facts").textContent = facts;

  // Under the pointer: where that is, in the map's metres.
  const sign = (v) => (v < 0 ? "−" : "") + Math.abs(v).toFixed(2);
  canvas.addEventListener("pointermove", (e) => {
    const box = canvas.getBoundingClientRect();
    const [x, y] = toWorld(((e.clientX - box.left) / box.width) * width, ((e.clientY - box.top) / box.height) * height);
    el("map-facts").textContent = facts + "  ·  x " + sign(x) + " m, y " + sign(y) + " m";
  });
  canvas.addEventListener("pointerleave", () => { el("map-facts").textContent = facts; });

  main.classList.add("has-map");
  section.hidden = false;
  paint();
  new ResizeObserver(paint).observe(canvas);
  window.medbotMap = { name: map.name, width, height, resolution, origin, toPixel, toWorld, canvas };
})();
