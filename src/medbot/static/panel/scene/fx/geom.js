// Pure helpers for the animated paths (scene/fx/paths.js): no DOM, no three, so node's tests run them.
// Points are [x, y] in metres in the map's frame.

export const WALK_MPS = 1.2; // ASSUMED: a person's walking pace, for "about 20 s" and for how fast the chevrons flow

// The length of a polyline, in metres.
export function lengthOf(points) {
  let d = 0;
  for (let i = 1; i < points.length; i++) d += Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]);
  return d;
}

// The point at share t (0 to 1) of the way along, by arc length.
export function pointAt(points, t) {
  if (!points.length) return null;
  if (points.length === 1) return points[0].slice();
  const want = Math.max(0, Math.min(1, t)) * lengthOf(points);
  let d = 0;
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1], b = points[i], step = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (d + step >= want && step > 0) {
      const k = (want - d) / step;
      return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
    }
    d += step;
  }
  return points[points.length - 1].slice();
}

// n points spread evenly along the polyline, its first and last points kept.
export function resample(points, n) {
  if (!points.length) return [];
  const total = lengthOf(points), out = [points[0].slice()];
  if (total < 1e-9 || n < 2) return Array.from({ length: Math.max(1, n) }, () => points[0].slice());
  let i = 1, d = 0;
  for (let k = 1; k < n - 1; k++) {
    const want = (k / (n - 1)) * total;
    while (i < points.length) {
      const a = points[i - 1], b = points[i], step = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (d + step >= want && step > 0) {
        const t = (want - d) / step;
        out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]);
        break;
      }
      d += step;
      i++;
    }
    if (out.length === k) out.push(points[points.length - 1].slice());
  }
  out.push(points[points.length - 1].slice());
  return out;
}

// Between two polylines: both made of the same number of even steps, then each point slid from a to b.
// t 0 gives a (resampled), 1 gives b (resampled). A morph, not a blink, when the start moves.
export function between(a, b, t, n = morphSteps(a, b)) {
  const ra = resample(a, n), rb = resample(b, n);
  return ra.map((p, i) => [p[0] + (rb[i][0] - p[0]) * t, p[1] + (rb[i][1] - p[1]) * t]);
}
export const morphSteps = (a, b) => Math.max(24, Math.min(200, Math.ceil(Math.max(lengthOf(a), lengthOf(b)) / 0.25)));

// Fewer points for a long planner path: drops a point that lies within tol metres of the line from the
// last kept one to the next (Douglas-Peucker). The planner gives a point every few centimetres.
export function simplify(points, tol = 0.04) {
  if (points.length < 3) return points.map((p) => p.slice());
  const keep = new Uint8Array(points.length);
  keep[0] = keep[points.length - 1] = 1;
  const stack = [[0, points.length - 1]];
  while (stack.length) {
    const [i0, i1] = stack.pop();
    const [ax, ay] = points[i0], [bx, by] = points[i1];
    const dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1e-9;
    let far = -1, worst = tol;
    for (let i = i0 + 1; i < i1; i++) {
      const d = Math.abs((points[i][0] - ax) * dy - (points[i][1] - ay) * dx) / len;
      if (d > worst) { worst = d; far = i; }
    }
    if (far >= 0) { keep[far] = 1; stack.push([i0, far], [far, i1]); }
  }
  return points.filter((_, i) => keep[i]).map((p) => p.slice());
}

// "about 20 s", "about 1 min 30 s", "about 4 min": the walk at WALK_MPS. Rounded, as a guess should be.
export function walkWords(metres, mps = WALK_MPS) {
  if (!Number.isFinite(metres) || metres < 0) return "";
  const s = metres / mps;
  if (s < 60) return "about " + Math.max(5, Math.round(s / 5) * 5) + " s";
  if (s < 300) {
    const r = Math.round(s / 10) * 10, m = Math.floor(r / 60), rest = r - 60 * m;
    return "about " + m + " min" + (rest ? " " + rest + " s" : "");
  }
  return "about " + Math.round(s / 60) + " min";
}

// The label that rides a path: "AED · 23 m · about 20 s", and why it is not to be trusted where it is not.
export function pathWords(label, metres, { guessed = false, smoky = false, closed = false } = {}) {
  if (closed) return label + " · no clear way";
  const parts = [label, Math.round(metres) + " m", walkWords(metres)];
  if (guessed) parts.push("not scanned");
  if (smoky) parts.push("the usual way is in smoke");
  return parts.join(" · ");
}

// Ease out: fast at first, slow at the end, as a line drawn by hand.
export const easeOut = (t) => 1 - Math.pow(1 - Math.max(0, Math.min(1, t)), 3);
export const easeInOut = (t) => { t = Math.max(0, Math.min(1, t)); return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; };
