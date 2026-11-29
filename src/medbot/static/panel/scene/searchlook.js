// The simulated search's visual rules, as plain functions with no imports: search.js and explore.js
// draw with them, and tests/searchlook.test.mjs holds them. One language on the map:
//
//   not seen          nothing drawn: the plain floor
//   seen (LiDAR)      a faint tint                       (explore.js, Explore the building)
//   searched (camera) a stronger tint                    (explore.js)
//   frontier          a thin bright edge, only while the search runs
//   where Cerber looks now   the camera's fan, with a crisp edge, only while it walks and looks (search.js)
//   still to visit    small hollow rings (Search this room); the next one is the path's goal mark while Cerber walks
//   looked from       small faint dots
//   the person found  the one loud mark: a filled ring of the find's error radius, in the casualty colour
//
// Nothing of a search stays on the map after it ends but what it found out: the tints (what was seen and
// searched) and the find. Viewpoints, frontiers, the fan and the report point go.

const RUNNING = new Set(["starting", "walking", "looking", "facing", "paused"]);
const LOOKING = new Set(["starting", "walking", "looking", "facing"]);

// Is this search report a run still under way? Paused counts: the watchdog has the robot for a while.
export const isRunning = (search) => !!search && RUNNING.has(search.phase);
// Does the camera's fan show? Only while the search walks and looks.
export const isLooking = (search) => !!search && LOOKING.has(search.phase);

// The tone of a cell value of Explore the building's grid (0 not seen, 1 seen, 2 searched, 3 wall,
// 4 frontier): a frontier is an edge only while the search runs; after it, seen floor.
export const cellTone = (value, running) => (value === 4 && !running ? 1 : value >= 0 && value <= 4 ? value : 0);

// What each viewpoint of Search this room shows: "done" (a faint dot), "later" (a hollow ring) or null
// (nothing). The next one shows nothing while Cerber walks to it: the path's goal mark is there already.
// After the run, none.
export function viewpointMarks(search) {
  if (!isRunning(search) || !Array.isArray(search.points)) return [];
  return search.points.map((_, i) => (i < search.next ? "done" : i === search.next && search.phase === "walking" ? null : "later"));
}

// The report point shows only while Cerber walks back to it, as a wide ring round the path's goal mark.
export const showsReport = (search) => !!search && !!search.report_to && search.phase === "returning";

// How far a ray goes before something is in the way, to a fraction of a step: step out, then halve
// back between the last free point and the first blocked one, so the fan's edge does not jump a half
// cell at a time while the robot moves. blocked(d) says whether the point d metres out is in the way.
export function rayLength(blocked, far, step, refine = 4) {
  let d = step;
  while (d < far && !blocked(d)) d += step;
  if (d >= far) return far;
  let lo = Math.max(0, d - step), hi = d;
  for (let i = 0; i < refine; i++) {
    const mid = (lo + hi) / 2;
    if (blocked(mid)) hi = mid; else lo = mid;
  }
  return Math.min(far, lo);
}

// The radius a find's ring is drawn at: its error radius, never smaller than a person seen from above.
export const findRadius = (radius) => Math.max(0.6, typeof radius === "number" && radius > 0 ? radius : 0);
