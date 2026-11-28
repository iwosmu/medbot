// The real robot's own odometry, as the panel reads it: /api/pose's "robot" block (medbot
// --robot-odom, src/medbot/nav/odom.py, docs/position.md). Nothing here touches the page or
// three, so the menu and the scene both use it and it can be checked on its own (node).
//
// api.js adds two fields to the server's block: `heard_at`, the page's performance.now()
// when the block came, and `phone`, true when a phone pose exists ("From the phone").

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
  const look = !robot.pose ? "none" : state === "fresh" ? "live" : "stale";
  return { state, age, look };
}

import { num } from "./menu/words.js";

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
  const p = robot.pose;
  const where = p ? "at " + num(p.x) + ", " + num(p.y) + " m · heading " + degrees(p.heading) + "° · " + walked : o.state === "none" ? "" : walked;
  const by = { operator: "Placed on the map by the operator.", phone: "Placed on the map from the phone." }[robot.placed_by] || "";
  if (o.state === "none") return { mode: "No odometry", where, why: ["No odometry from the robot yet.", ended].filter(Boolean).join(" "), kind: "wait", place: false };
  if (o.state === "stale") {
    const gone = "No odometry for " + Math.max(1, Math.round(o.age)) + " s.";
    return { mode: "No odometry", where, why: [gone, p ? "The model shows its last place." : "", ended].filter(Boolean).join(" "), kind: "stale", place: false };
  }
  if (!robot.standing) return { mode: "Lying down", where, why: "Its odometry starts when it stands up. Place it on the map after that.", kind: "wait", place: false };
  if (!p) return { mode: "Not placed", where, why: [sentence(robot.dropped_why), "Standing, but not on the map yet. Show where it is."].filter(Boolean).join(" "), kind: "ask", place: true };
  return { mode: "Standing", where, why: by, kind: "live", place: true };
}
