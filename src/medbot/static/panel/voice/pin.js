// The tag of a conversation: when the operator starts talking with a person the robot has found,
// an "Injured person" tag goes on the map where the robot stands. Here is only the decision,
// with nothing of the page in it, so it can be checked on its own (node, tests/test_voice_pin.py).
//
// The rule:
//   - the tag goes where the robot the panel shows stands: the real one when the panel shows the
//     real one (its place on the map, from its odometry), else the simulated one;
//   - a real robot that is not on the map gets no tag, and never the simulated one's place:
//     a tag in a made-up place would send people there;
//   - no second tag: with an Injured person tag already within NEAR_M, that one is the conversation's.

export const TYPE = "casualty"; // the panel's "Injured person" (src/medbot/incidents/store.py)
export const NEAR_M = 1.5;
export const NOTE_MAX = 2000; // the longest note the server takes (MAX_TEXT in src/medbot/incidents/api.py)
export const KEPT = 5;        // how many interviews a tag's note names: the newest ones
const GONE = new Set(["resolved", "false_alarm"]); // a tag in one of these no longer says "a person is here"

// what:
//   real       the panel shows the real robot (state.js's isReal())
//   look       the real robot's look from odom.js's odomNow(): "live", "stale", "none"; null with no odometry at all
//   robot      the real robot's place on the map {x, y}, or null
//   twin       the simulated robot's place {x, y}, or null
//   incidents  the tags on the map
// Returns one of:
//   { at: {x, y}, simulated, stale }   put a new tag here
//   { existing }                        this tag is already here: it is the conversation's
//   { why }                             no tag, and a sentence for the operator
export function pinFor({ real, look, robot, twin, incidents }) {
  let at, simulated = false, stale = false;
  if (real) {
    if (!robot || !look || look === "none" || !Number.isFinite(robot.x) || !Number.isFinite(robot.y)) {
      return { why: "No tag for this conversation: the robot is not on the map. Place it, or place an Injured person tag yourself." };
    }
    at = robot;
    stale = look !== "live";
  } else {
    if (!twin || !Number.isFinite(twin.x) || !Number.isFinite(twin.y)) {
      return { why: "No tag for this conversation: the panel does not know where Cerber is yet." };
    }
    at = twin;
    simulated = true;
  }
  const existing = (incidents || []).find((i) => i.type === TYPE && !GONE.has(i.status) && Math.hypot(i.x - at.x, i.y - at.y) <= NEAR_M);
  if (existing) return { existing };
  return { at: { x: at.x, y: at.y }, simulated, stale };
}

// What the panel's line says about it.
export function pinWords(pin, name) {
  if (pin.why) return pin.why;
  if (pin.existing) return (pin.existing.name || "An Injured person tag") + " is already here: it is this conversation's tag.";
  const where = pin.simulated ? "where the simulated Cerber stands" : pin.stale ? "at Cerber's last known place" : "where Cerber stands";
  return (name || "Injured person") + " tagged " + where + ". Drag the pin if the person is elsewhere.";
}

// The first line of a new tag's note: who put it there and from which position. The panel's line says the
// same and is gone in seconds; without this the tag would look like one a person dragged to that spot.
export function pinOrigin(pin) {
  if (!pin.at) return "";
  return "Placed by the voice link " + (pin.simulated ? "where the simulated Cerber stood." : pin.stale ? "at Cerber's last known place." : "where Cerber stood.");
}

// The line a tag's note gets for an interview: its id, never its words (a tag goes whole into the mission log).
// Each conversation at a tag adds a line, and the server refuses a note over NOTE_MAX characters: so only the
// newest KEPT interviews are named, the oldest line goes first, and a note the operator has filled with their
// own words is left as it is.
export function noteWith(note, interviewId) {
  const line = "Voice interview " + interviewId;
  const had = String(note || "");
  const body = had.replace(/\s+$/, "");
  const out = body ? body.split("\n") : [];
  if (out.some((l) => l.trim() === line)) return had;
  out.push(line);
  const older = () => out.findIndex((l, i) => i < out.length - 1 && /^Voice interview \S+$/.test(l.trim()));
  const named = () => out.filter((l) => /^Voice interview \S+$/.test(l.trim())).length;
  while ((named() > KEPT || out.join("\n").length > NOTE_MAX) && older() >= 0) out.splice(older(), 1);
  return out.join("\n").length > NOTE_MAX ? had : out.join("\n");
}
