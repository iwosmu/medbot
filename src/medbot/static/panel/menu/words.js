// What the menu says in words: numbers as an operator reads them, the
// mission log's events as short sentences, and why the twin refused or
// stopped. Nothing here touches the page, so it can be checked on its own.

// A number with a true minus sign and a fixed count of decimals: "−1.5".
export function num(value, decimals = 1) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "–";
  const text = Math.abs(value).toFixed(decimals);
  return (value < 0 && Number(text) !== 0 ? "−" : "") + text;
}

// A place on the map: "3.2, −1.5".
export const place = (x, y) => num(x) + ", " + num(y);

// The time of day of an ISO timestamp, on this computer's clock: "15:02".
export function clock(ts) {
  const at = new Date(ts);
  if (Number.isNaN(at.getTime())) return "";
  return String(at.getHours()).padStart(2, "0") + ":" + String(at.getMinutes()).padStart(2, "0");
}

export const STATUSES = [
  ["open", "Open"],
  ["confirmed", "Confirmed"],
  ["resolved", "Resolved"],
  ["false_alarm", "False alarm"],
];
export const statusWord = (status) => (STATUSES.find(([key]) => key === status) || [status, plain(status)])[1];

export const MODES = { idle: "Idle", walking: "Walking", turning: "Turning", blocked: "Blocked" };

// A name of the server's as words: "false_alarm" is "false alarm".
function plain(name) {
  return String(name ?? "").replace(/[._]+/g, " ").trim();
}
const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

// Why a click on the floor was refused (the twin's `rejected` message). A
// message with no id answers "put Cerber here" (a teleport): there the
// words are about standing, not about reaching.
export function rejectedWords(reason, put = false) {
  const cannot = put ? "Cerber cannot stand there" : "Cerber cannot reach that place";
  return {
    occupied: cannot + ": something is in the way.",
    unknown: cannot + ": it has not been seen.",
    unreachable: put ? cannot + ": it is too close to something." : cannot + ".",
    blocked: cannot + ": a Blocked path tag is in the way.",
    recovery: "The simulated watchdog holds Cerber after a lost link: answer it first.",
    link: "The simulated link is down: medbot does not drive without it.",
    out_of_map: "That place is off the map.",
    no_map: put ? "There is no map to stand on." : "There is no map to walk on.",
  }[reason] || cannot + ".";
}

// Why the twin stopped, when the operator did not ask for it. null: nothing to say.
// It is the simulation that stopped, and its signal is a model: the line says so.
export function stoppedWords(reason) {
  return {
    blocked: "The simulated Cerber stopped: the way is blocked.",
    silent: "The simulated Cerber stopped: no page was watching.",
    link: "The simulated Cerber stopped: its simulated link is gone.",
  }[reason] || null;
}

const STOPPED = { operator: "stopped", blocked: "stopped: way blocked", silent: "stopped: nobody watching", link: "stopped: simulated link gone", map: "stopped: a new map came" };
const WALK_ENDED = { arrived: "arrived", cancelled: "stopped", blocked: "stopped, blocked", "lost pose": "stopped, position lost" };
const STATUS_DONE = { open: "reopened", confirmed: "confirmed", resolved: "resolved", false_alarm: "marked a false alarm" };
// Events the operator should not miss when reading down the log.
const WARN = new Set(["twin.rejected", "twin.blocked", "battery.low", "signal.low"]);
// What only the simulation writes today. Each line says "source": "sim" since 2026-11-28; an older line
// of these kinds has no source and is the simulation's all the same. A line that names another source
// (one day: the robot's own battery) is not called simulated.
const SIMULATED = /^(twin\.|battery\.low$|signal\.low$)/;
export const isSimulated = (kind, data) => (data && data.source != null ? data.source === "sim" : SIMULATED.test(String(kind)));

const isObject = (v) => !!v && typeof v === "object";

// What an "incident.updated" event changed. The server writes
// {id, type, name, changed: {field: new}, was: {field: old}}; the mock in
// api.js writes the changed fields flat, {id, field: new}. Both are read.
function changedIn(d) {
  if (isObject(d.changed)) return d.changed;
  const { id, ...flat } = d;
  return flat;
}

// Makes the function that turns the log's events into sentences. Give it
// the events in their order: it remembers each incident's name, for the
// events that carry only an id (the mock's "incident.deleted"). `labelOf`
// gives a type's label ("casualty" is "Injured person"), when the caller has it.
export function createTeller(labelOf = plain) {
  const names = new Map();

  function sentence(kind, data) {
    const d = isObject(data) ? data : {};
    const known = d.id != null ? names.get(d.id) : undefined;
    // The log is kept and taken away as a file: a line of the simulation says so in its own words.
    const sim = isSimulated(kind, d), cerber = sim ? "Simulated Cerber" : "Cerber";
    switch (kind) {
      case "mission.started": return "Mission started";
      case "map.changed": return "New map from the phone" + (d.map ? ": " + d.map : "");
      case "incident.created": return (d.name || "A tag") + " placed";
      case "incident.updated": {
        const c = changedIn(d);
        // The name it had: `was.name` when the name itself changed, else the server's `name`, else what was remembered.
        const who = (isObject(d.was) && d.was.name) || (isObject(d.changed) && !("name" in c) && d.name) || known || "A tag";
        if ("status" in c) return who + " " + (STATUS_DONE[c.status] || "is " + plain(c.status));
        if ("x" in c || "y" in c) return who + " moved";
        if ("name" in c) return "Renamed to " + c.name;
        if ("type" in c) return who + ": now " + String(labelOf(c.type) || plain(c.type)).toLowerCase();
        if ("outcome" in c) return who + ": outcome written";
        if ("note" in c) return who + ": note written";
        return who + " changed";
      }
      case "incident.deleted": return (d.name || known || "A tag") + " deleted";
      case "twin.goto": return cerber + " sent to " + place(d.x, d.y);
      case "twin.arrived": return cerber + " arrived";
      case "twin.stopped": return cerber + " " + (STOPPED[d.reason] || "stopped");
      case "twin.rejected": return cerber + (d.what === "teleport" ? " cannot stand at " : " cannot reach ") + place(d.x, d.y) + (d.reason === "blocked" ? ": blocked path" : "");
      case "twin.blocked": return cerber + (d.by === "tag" ? " stopped at a blocked path: no way round" : " is blocked");
      case "twin.replanned": return cerber + " goes another way: blocked path";
      case "twin.teleport": return cerber + " put at " + place(d.x, d.y);
      case "explore.started": return cerber + " started exploration (" + (d.strategy || "gain") + ", " + num(d.budget_s, 0) + " s)";
      case "explore.found": return cerber + " found " + (d.name || "a person") + " (not an incident) at " + place(d.x, d.y);
      case "explore.done": return cerber + " finished exploration" + (d.reason ? ": " + d.reason : "");
      case "explore.stopped": return cerber + " stopped exploration" + (d.reason ? ": " + d.reason : "");
      case "recovery.bumped": return cerber + " walk back stopped by a wall at " + place(d.x, d.y);
      case "recovery.state": return cerber + " link-loss: " + plain(d.state) + (d.leg ? " (leg " + d.leg + ")" : "") + (d.reason ? " · " + d.reason : "");
      // A real walk (medbot --allow-walk): the robot itself moved. Each line says "source": "real".
      case "walk.planned": return "Real Cerber: walk planned to " + place(d.x, d.y) + ", " + num(d.length_m) + " m";
      case "walk.refused": return "Real Cerber: walk refused" + (d.reason ? ": " + d.reason : "");
      case "walk.started": return "Real Cerber started walking, " + num(d.length_m) + " m" + (d.checked_by_odometry ? "" : ", no odometry to check against");
      case "walk.ended": return "Real Cerber " + (WALK_ENDED[d.outcome] || "stopped") + (d.outcome !== "arrived" && d.reason ? ": " + d.reason : "") + (typeof d.walked_m === "number" ? ", walked " + num(d.walked_m, 2) + " m" : "");
      case "battery.low": return (sim ? "Simulated battery" : "Battery") + " under 20 %";
      case "signal.low": return (sim ? "Simulated signal" : "Signal") + " is weak";
      default: return capital(plain(kind)) || "Something happened";
    }
  }

  // {seq, time, text, warn, sim} for one event.
  return function tell(event) {
    const d = isObject(event.data) ? event.data : {};
    if (event.kind === "incident.created" && d.id != null) names.set(d.id, d.name);
    const text = sentence(event.kind, event.data);
    // After the sentence: "Renamed to …" and what follows use the new name.
    if (event.kind === "incident.updated" && d.id != null) {
      const renamed = changedIn(d).name || (isObject(d.changed) && d.name);
      if (renamed) names.set(d.id, renamed);
    }
    const warn = WARN.has(event.kind) || (event.kind === "twin.stopped" && ["blocked", "silent", "link"].includes(d.reason))
      || event.kind === "walk.refused" || (event.kind === "walk.ended" && d.outcome !== "arrived");
    return { seq: event.seq, time: clock(event.ts), text, warn, sim: isSimulated(event.kind, d) };
  };
}

// The name a new tag gets before the operator types one: the label and the
// next number, "Fire 2". The highest number in use counts, not how many
// there are: after "Fire 1" was deleted, the next is still "Fire 3".
export function nextName(label, incidents) {
  let last = 0;
  for (const { name } of incidents) {
    if (typeof name !== "string" || !name.startsWith(label + " ")) continue;
    const n = Number(name.slice(label.length + 1));
    if (Number.isInteger(n) && n > last) last = n;
  }
  return label + " " + (last + 1);
}
