// The real robot's own odometry, as the panel reads it: /api/pose's "robot" block (medbot
// --robot-odom, src/medbot/nav/odom.py, docs/position.md). Nothing here touches the page or
// three, so the menu and the scene both use it and it can be checked on its own (node).
//
// api.js adds three fields to the server's block: `heard_at`, the page's performance.now()
// when the block came, `phone`, true when a phone pose exists ("From the phone"), and `fused`,
// /api/pose's "fused" block (nav/fused.py: the phone fused with the odometry and the IMU), or null
// without --phone-pose. With a fused pose the model stands there, not at the odometry's own place.

// Where the model stands: the fused pose when the server has one, else the odometry's own placed pose.
//   { x, y, heading, fused: true | false, source: "phone" | "odometry" | "none" | null } or null
export function robotPose(robot) {
  if (!robot) return null;
  const f = robot.fused;
  if (f && typeof f.x === "number") return { x: f.x, y: f.y, heading: f.yaw, fused: true, source: f.source };
  return robot.pose ? { ...robot.pose, fused: false, source: null } : null;
}

// The odometry as it is now. The server's age grows while the page does not hear from it:
// a block that said "fresh" 3 s ago is stale now.
//   state  "none" | "fresh" | "stale"
//   age    seconds since the last fresh odometry, or null
//   look   how the model is drawn: "live" (placed, fresh), "stale" (placed, no fresh odometry), "none" (not on the map)
export function odomNow(robot, now) {
  if (!robot) return null;
  const since = Number.isFinite(robot.heard_at) && Number.isFinite(now) ? Math.max(0, now - robot.heard_at) / 1000 : 0;
  const age = typeof robot.age === "number" ? robot.age + since : null;
  let state = robot.state;
  if (state === "fresh" && age !== null && age > robot.stale_after) state = "stale";
  let look = !robot.pose ? "none" : state === "fresh" ? "live" : "stale";
  const p = robotPose(robot);
  if (p && p.fused) look = p.source !== "none" && since <= 1 ? "live" : "stale"; // the fused pose: live on the phone or a bridge
  return { state, age, look };
}

import { num, place } from "./menu/words.js";

const sentence = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) + "." : "");
const degrees = (rad) => Math.round((((rad * 180) / Math.PI) % 360 + 360) % 360);

// What the menu says about the real robot.
//   mode   one or two words, large: "Standing", "Lying down", "Not placed", "No odometry"
//   where  "at 3.2, −1.5 m · heading 90° · walked 1.4 m", or only the walk when it is not on the map
//   why    one line of what to know or do, or ""
//   kind   "live" | "stale" | "ask" | "wait": the colour of the mode's dot
//   place  true when "The robot is here" can work now (fresh odometry, standing)
export function odomWords(robot, now) {
  const o = odomNow(robot, now);
  if (!o) return null;
  const ended = sentence(robot.ended);
  const walked = "walked " + num(robot.walked_m) + " m";
  const p = robotPose(robot);
  const where = p ? "at " + num(p.x) + ", " + num(p.y) + " m · heading " + degrees(p.heading) + "° · " + walked : o.state === "none" ? "" : walked;
  const by = [{ operator: "Placed on the map by the operator.", phone: "Placed on the map from the phone." }[robot.placed_by] || "", fusedWords(robot.fused)].filter(Boolean).join(" ");
  if (o.state === "none") return { mode: "No odometry", where, why: ["No odometry from the robot yet.", ended].filter(Boolean).join(" "), kind: "wait", place: false };
  if (o.state === "stale") {
    const gone = "No odometry for " + Math.max(1, Math.round(o.age)) + " s.";
    return { mode: "No odometry", where, why: [gone, p ? (p.fused ? "" : "The model shows its last place.") : "", ended, fusedWords(robot.fused)].filter(Boolean).join(" "), kind: "stale", place: false };
  }
  if (!robot.standing) return { mode: "Lying down", where, why: "Its odometry starts when it stands up. Place it on the map after that.", kind: "wait", place: false };
  if (!robot.pose) return { mode: "Not placed", where, why: [sentence(robot.dropped_why), "Standing, but not on the map yet. Show where it is.", fusedWords(robot.fused)].filter(Boolean).join(" "), kind: "ask", place: true };
  return { mode: "Standing", where, why: by, kind: "live", place: true };
}

// One sentence on the fused pose: what it rests on now. "" without one.
export function fusedWords(f) {
  if (!f) return "";
  const pm = typeof f.sigma_xy === "number" ? " (±" + Math.round(200 * f.sigma_xy) + " cm)" : "";
  if (f.source === "phone") return "Pose: the phone, with the odometry" + pm + ".";
  if (f.source === "odometry") {
    return "Pose: the odometry alone for " + num(f.since_phone_s) + " s, " + num(f.dead_m, 2) + " m since the phone" + pm +
      " (a walk goes on " + Math.round(100 * f.bridge_speed) + " % as fast, " + num(f.gap_s) + " s or " + num(f.gap_m) + " m at most). " + sentence(f.why);
  }
  return "No fused pose: " + (f.why || "no phone fix yet") + ".";
}

// What the menu says about a real walk (/api/walk's "walk", medbot --allow-walk, nav/walk.py).
// note: why the last plan or start was refused, or null.
//   title     one line, large: "Plan: 2.2 m", "Walking: 1.1 of 2.2 m", "Arrived"
//   line      what to know or do
//   kind      "off" | "idle" | "plan" | "live" | "done" | "warn"
//   go        true when "Walk here" and "Cancel" are offered
//   progress  0 to 1 while it walks, else null
const ENDED = { arrived: "Arrived", cancelled: "Stopped", blocked: "Stopped: blocked", "lost pose": "Stopped: position lost" };
// The check against the odometry (nav/walk.py CrossCheck), from the walk's start: what each source walked, so the
// operator sees the scale, and how far apart they moved against the limit, which grows with the walk.
export function checkWords(c) {
  const walked = typeof c.phone_m === "number" && typeof c.odom_m === "number" ? "phone " + num(c.phone_m, 2) + " m, odometry " + num(c.odom_m, 2) + " m, " : "phone and odometry ";
  return walked + num(c.gap_m, 2) + " m apart" + (typeof c.limit_m === "number" ? " (limit " + num(c.limit_m, 2) + " m)" : "");
}

export function walkWords(walk, note) {
  if (!walk) return null;
  const refused = note ? "Not possible: " + note + "." : "";
  if (!walk.allowed) return { title: "Real walks are off", line: sentence(String(walk.why_off || "").replace(/^real walks are off:\s*/i, "")), kind: "off", go: false, progress: null };
  const r = walk.rules || {};
  if (walk.state === "walking" && walk.plan && typeof walk.plan.turn === "number") { // Lead to safety looks back (nav/follower.py Turner)
    return { title: "Turning on the spot", line: "To look back for the person · " + Math.round((walk.progress && walk.progress.seconds) || 0) + " s", kind: "live", go: false, progress: null };
  }
  if (walk.state === "walking" && walk.progress) {
    const p = walk.progress, c = walk.check;
    return {
      title: "Walking: " + num(p.along_m) + " of " + num(p.length_m) + " m",
      line: [Math.round(p.seconds) + " s", c ? checkWords(c) : "no odometry to check the phone against"].join(" · "),
      kind: "live", go: false, progress: p.length_m > 0 ? Math.min(1, p.along_m / p.length_m) : 0,
    };
  }
  if (walk.state === "planned" && walk.plan) {
    const g = walk.plan.goal;
    return { title: "Plan: " + num(walk.plan.length_m) + " m", line: refused || "To " + place(g.x, g.y) + ". Nothing moves before Walk here.", kind: refused ? "warn" : "plan", go: true, progress: null };
  }
  const idle = "Click the floor where the robot should go: up to " + num(r.max_plan_m) + " m, " + num(r.vx) + " m/s. Nothing moves before Walk here.";
  if (walk.state === "ended" && walk.result) {
    const x = walk.result;
    if (x.turn) return { title: x.outcome === "arrived" ? "Turned on the spot" : ENDED[x.outcome] || "Stopped", line: refused || sentence(x.reason), kind: refused || x.outcome !== "arrived" ? "warn" : "done", go: false, progress: null };
    const far = typeof x.to_goal_m === "number" && !/from the goal/.test(x.reason || "") ? " " + num(x.to_goal_m, 2) + " m from the goal, as the phone says." : "";
    const far2 = far + (typeof x.walked_m === "number" ? " Walked " + num(x.walked_m, 2) + " m." : "") + (x.check ? " " + sentence(checkWords(x.check)) : "");
    return { title: ENDED[x.outcome] || sentence(x.outcome).slice(0, -1), line: refused || sentence(x.reason) + far2, kind: refused || x.outcome !== "arrived" ? "warn" : "done", go: false, progress: null };
  }
  return { title: "Walk", line: refused || idle, kind: refused ? "warn" : "idle", go: false, progress: null };
}
