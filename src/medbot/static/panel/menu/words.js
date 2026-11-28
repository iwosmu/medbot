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
    link: "The simulated Cerber stopped: its simulated signal is too weak.",
  }[reason] || null;
}

const STOPPED = { operator: "stopped", blocked: "stopped: way blocked", silent: "stopped: nobody watching", link: "stopped: simulated signal too weak", map: "stopped: a new map came" };
const WALK_ENDED = { arrived: "arrived", cancelled: "stopped", blocked: "stopped, blocked", "lost pose": "stopped, position lost" };
const STATUS_DONE = { open: "reopened", confirmed: "confirmed", resolved: "resolved", false_alarm: "marked a false alarm" };
// Events the operator should not miss when reading down the log.
const WARN = new Set(["twin.rejected", "twin.blocked", "battery.low", "signal.low", "search.found", "lead.person_not_seen", "lead.refused"]);
const SEARCH_STOPPED = { operator: "stopped by the operator", blocked: "stopped: the way is blocked", silent: "stopped: no page was watching", replaced: "started again" };
// What only the simulation writes today. Each line says "source": "sim" since 2026-11-28; an older line
// of these kinds has no source and is the simulation's all the same. A line that names another source
// (one day: the robot's own battery) is not called simulated.
const SIMULATED = /^(twin\.|search\.|battery\.low$|signal\.low$)/; // a lead's lines always say their source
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
    const search = sim ? "Simulated search" : "Real Cerber's search";
    const lead = sim ? "Simulated lead" : "Real Cerber's lead";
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
      // The places of the map (docs/places.md): exits, ways in, AEDs. Information only.
      case "place.added": return "Place added: " + (d.name || "a place") + (d.label || d.kind ? " (" + (d.label || plain(d.kind)) + ")" : "");
      case "place.changed": {
        const c = isObject(d.changed) ? d.changed : {};
        const was = isObject(d.was) ? d.was : {};
        if ("name" in c) return "Place renamed: " + (was.name || "a place") + " is now " + c.name;
        if ("x" in c || "y" in c) return "Place moved: " + (d.name || "a place");
        if (c.source === "operator") return "Place checked: " + (d.name || "a place") + " is there";
        if ("kind" in c) return (d.name || "A place") + " is now: " + (d.label || plain(c.kind));
        if ("note" in c) return (d.name || "A place") + ": note written";
        return "Place changed: " + (d.name || "a place");
      }
      case "place.removed": return "Place removed: " + (d.name || "a place");
      case "twin.goto": return cerber + " sent to " + place(d.x, d.y);
      case "twin.arrived": return cerber + " arrived";
      case "twin.stopped": return cerber + " " + (STOPPED[d.reason] || "stopped");
      case "twin.rejected": return cerber + (d.what === "teleport" ? " cannot stand at " : " cannot reach ") + place(d.x, d.y) + (d.reason === "blocked" ? ": blocked path" : "");
      case "twin.blocked": return cerber + (d.by === "tag" ? " stopped at a blocked path: no way round" : " is blocked");
      case "twin.replanned": return cerber + " goes another way: blocked path";
      case "twin.teleport": return cerber + " put at " + place(d.x, d.y);
      // A real walk (medbot --allow-walk): the robot itself moved. Each line says "source": "real".
      case "walk.planned": return "Real Cerber: walk planned to " + place(d.x, d.y) + ", " + num(d.length_m) + " m";
      case "walk.refused": return "Real Cerber: " + (d.turn ? "turn" : "walk") + " refused" + (d.reason ? ": " + d.reason : "");
      case "walk.turn": return "Real Cerber turns on the spot to look back";
      case "walk.started": return "Real Cerber started walking, " + num(d.length_m) + " m" + (d.checked_by_odometry ? "" : ", no odometry to check against");
      case "walk.ended": return "Real Cerber " + (WALK_ENDED[d.outcome] || "stopped") + (d.outcome !== "arrived" && d.reason ? ": " + d.reason : "") + (typeof d.walked_m === "number" ? ", walked " + num(d.walked_m, 2) + " m" : "");
      // The search (docs/search.md): the simulated one (twin/search.py), or the real robot's (search/real.py, "source": "real").
      case "search.planned": return search + " planned: " + d.viewpoints + (d.viewpoints === 1 ? " viewpoint, " : " viewpoints, ") + percent(d.covered) + " of the floor in view";
      case "search.refused": return search + " refused" + (d.reason ? ": " + d.reason : "");
      case "search.skipped": return search + ": a viewpoint left out" + (d.reason ? ": " + d.reason : "");
      case "search.started": return search + " started: " + d.viewpoints + (d.viewpoints === 1 ? " viewpoint, " : " viewpoints, ") + percent(d.covered) + " of the floor in view";
      case "search.found": return search + " found a person at " + place(d.x, d.y) + ", within " + num(d.radius) + " m";
      case "search.returning":
        if (!sim) return "Real Cerber goes back, to " + place(d.x, d.y) + (d.to ? " (" + d.to + ")" : "");
        if (typeof d.metres === "number" && d.metres < HERE_M) return "Simulated Cerber reports from where it stands (simulated signal " + num(d.dbm, 0) + " dBm)";
        return "Simulated Cerber goes back to report, to " + place(d.x, d.y) + (d.to === "signal" ? " (simulated signal " + num(d.dbm, 0) + " dBm)" : " (its start)");
      case "search.reported": return "Injured person reported" + (typeof d.held_s === "number" ? ", " + num(d.held_s, 0) + " s after the find" : "");
      case "search.returned": return search + " done in " + num(d.seconds, 0) + " s: " + (d.found ? "person found and reported" : "nobody found");
      case "search.stopped": return search + " " + (SEARCH_STOPPED[d.reason] || (!sim && d.reason ? "stopped: " + d.reason : "stopped"));
      // Lead to safety (docs/lead.md): the simulated Cerber (twin/lead.py), or the real one (lead/real.py, "source": "real").
      case "lead.planned": return lead + " planned: " + (d.exit || "an exit") + ", " + num(d.length_m) + " m by path, " + d.legs + (d.legs === 1 ? " leg" : " legs");
      case "lead.refused": return lead + " refused" + (d.reason ? ": " + d.reason : "");
      case "lead.started": return lead + " started, to " + (d.exit || "the exit") + ", " + num(d.mps) + " m/s";
      case "lead.leg": return lead + (d.back ? ": a leg back toward the person" : ": leg " + d.leg + " done, " + num(d.along_m) + " of " + num(d.of_m) + " m");
      case "lead.person_seen": return lead + ": person " + (d.by === "operator" ? "follows (the operator)" : "seen" + (typeof d.distance_m === "number" ? ", " + num(d.distance_m) + " m away" : ""));
      case "lead.waiting": return lead + ": waiting for the person";
      case "lead.person_not_seen": return lead + ": the person is not following" + (d.why ? " (" + d.why + ")" : "");
      case "lead.going_back": return lead + ": going back to the person";
      case "lead.resumed": return lead + " goes on" + (d.how ? ": " + d.how.replace(/^the operator: /, "") : "");
      case "lead.arrived": return lead + ": at the exit" + (d.exit ? ", " + d.exit : "");
      case "lead.ended": return lead + (d.reason === "at the exit" ? " done in " + num(d.seconds, 0) + " s" : " ended: " + (d.reason || "stopped"));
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
      || (event.kind === "search.stopped" && !["operator", "replaced"].includes(d.reason)) || event.kind === "search.refused"
      || event.kind === "walk.refused" || (event.kind === "walk.ended" && d.outcome !== "arrived")
      || (event.kind === "lead.ended" && d.reason !== "at the exit");
    return { seq: event.seq, time: clock(event.ts), text, warn, sim: isSimulated(event.kind, d) };
  };
}

const HERE_M = 0.3; // a report point this near is where the robot stands
const percent = (share) => (typeof share === "number" && Number.isFinite(share) ? Math.round(100 * share) + " %" : "–");

// Why "Search this room" was refused (the twin's "rejected" with "what": "search").
export function searchRefusedWords(reason) {
  return {
    no_map: "There is no map to search.",
    unreachable: "Cerber cannot search from here: it stands on no place it may walk.",
    blocked: "Cerber cannot search from here: a Blocked path tag holds it.",
  }[reason] || "The search could not start.";
}

// The search block of the menu, from the twin's "search" report (state.twin.search), or null for none yet.
// {kind, title, line, find, report, progress, button}: kind is the mode's dot (idle, live, warn, done).
export function searchWords(s) {
  const ready = { kind: "idle", title: "Ready", line: "Cerber walks to the places that see the whole floor, looks round, and comes back to where the signal is good to report.", find: null, report: null, progress: null, button: "Search this room" };
  if (!isObject(s)) return ready;
  const n = Array.isArray(s.points) ? s.points.length : 0;
  const f = isObject(s.find) ? s.find : null;
  const to = isObject(s.report_to) ? s.report_to : null;
  const find = f ? "Person at " + place(f.x, f.y) + " m, within " + num(f.radius) + " m · " + (f.how === "depth" ? "range from depth" : "range from the foot point") : null;
  const report = s.reported ? "Reported as an Injured person at " + num(s.reported.at_s, 0) + " s"
    : f ? "Held on the robot until the simulated signal is " + num(s.report_dbm, 0) + " dBm or better" : null;
  const here = to && typeof to.metres === "number" && to.metres < HERE_M;
  const back = here ? "where it stands: the simulated signal is " + num(to.dbm, 0) + " dBm" : to ? place(to.x, to.y) + (to.why === "signal" ? ", the nearest place with " + num(to.dbm, 0) + " dBm" : ", its start: the signal is good everywhere or nowhere") : "";
  const time = num(s.seconds, 0) + " s";
  switch (s.phase) {
    case "starting": case "walking": case "looking":
      return { kind: "live", title: s.phase === "looking" ? "Looking round" : "Searching", find, report,
        line: "Viewpoint " + Math.min(n, (s.next ?? 0) + 1) + " of " + n + " · " + percent(s.covered) + " of the floor in view · " + time,
        progress: n ? Math.min(1, (s.next ?? 0) / n) : null, button: null };
    case "facing":
      return { kind: "warn", title: "Person seen: turning to it", find, report, line: "For the phone's depth reading: the range from the foot point alone is poor far away · " + time, progress: null, button: null };
    case "returning":
      return { kind: f ? "warn" : "live", title: f ? (here ? "Person found: reporting" : "Person found: going back to report") : "Nobody found: going back", find, report, line: (here ? "From " : "To ") + back + " · " + time, progress: null, button: null };
    case "done":
      return { kind: f ? "warn" : "done", title: f ? "Person found and reported" : "Nobody found", find, report,
        line: "Done in " + time + (to ? (here ? " · reported from " : " · back at ") + back : ""), progress: null, button: "Search again" };
    case "stopped":
      return { kind: "idle", title: "Search stopped", find, report, line: capital(SEARCH_STOPPED[s.reason] || "stopped") + " · after " + time, progress: null, button: "Search again" };
    default:
      return ready;
  }
}

// The Lead to safety card (menu/lead.js), from the lead report (twin/lead.py or lead/real.py), or null for none.
// {kind, title, line, person, says, progress, buttons}: buttons are [do, label, big] in the order they are shown.
const LEAD_PERSON = { follows: "follows", stopped: "stopped", stays: "stays behind", nobody: "nobody there" };
export function leadWords(r, real) {
  const off = (why) => ({ kind: "idle", title: "Lead to safety", line: why, person: null, says: null, progress: null, buttons: [], off: true });
  if (!isObject(r)) return off(real ? "Real leads are off: start medbot with --allow-lead." : "There is no map.");
  if (r.state === "idle") {
    if (r.allowed === false && r.exits) return off(capital(r.why_off || "real leads are off") + ".");
    if (!r.exits) {
      const why = r.why_off && !/^no exit/.test(r.why_off) ? capital(r.why_off) + "." : "Exits and entries come from the map's places.";
      return { ...off(why), buttons: [["plan", "Add an exit on the map first", true, true]] };
    }
    return { kind: "idle", title: "Ready", line: "Cerber walks a person who can walk to the nearest exit, slowly, and checks that they follow.",
      person: null, says: null, progress: null, buttons: [["plan", "Lead to safety", true]] };
  }
  const exit = r.exit ? r.exit.name : "the exit";
  const of = r.legs ? " of " + r.legs : "";
  const rules = isObject(r.rules) ? r.rules : {};
  if (r.state === "planned") {
    return { kind: "ask", title: exit + ", " + num(r.length_m) + " m",
      warn: r.exit && r.exit.source === "plan" ? "This exit comes from the building plan and was not checked on the floor." : null,
      line: "By path. " + r.legs + (r.legs === 1 ? " leg" : " legs") + " of at most " + num(rules.leg_m) + " m at " + num(rules.mps) + " m/s. Cerber stops " + num(rules.short_m) + " m before the exit. Nothing moves until you confirm.",
      person: null, says: null, progress: null, buttons: [["go", "Confirm", true], ["cancel", "Cancel", false]] };
  }
  const p = isObject(r.person) ? r.person : null;
  const seen = r.seen_s == null ? "Person not seen yet" : (r.seen_by === "operator" ? "Person follows (you said so) " : "Person seen ") + num(r.seen_s, 0) + " s ago" + (typeof r.seen_m === "number" ? ", " + num(r.seen_m) + " m away" : "");
  const person = seen + (p ? " · simulated person: " + (LEAD_PERSON[p.doing] || p.doing) : "");
  const says = r.says ? "Cerber says: \u201C" + r.says + "\u201D" : null;
  const progress = r.walk_m ? Math.min(1, (r.along_m || 0) / r.walk_m) : null;
  const along = num(r.along_m) + " of " + num(r.walk_m) + " m · " + r.legs_done + (r.legs_done === 1 ? " leg done" : " legs done");
  const base = { person, says, progress };
  switch (r.state) {
    case "walking": return { ...base, kind: "live", title: "Leading: leg " + r.leg + of, line: "To " + exit + " · " + along, buttons: [["end", "End the lead", false]] };
    case "turning": return { ...base, kind: "live", title: "Turning to look back", line: along, buttons: [["follows", "Person follows", true]] };
    case "looking": return { ...base, kind: "live", title: "Looking for the person", line: along, buttons: [["follows", "Person follows", true]] };
    case "waiting": return { ...base, kind: "warn", title: "Waiting for the person", line: num(r.waited_s, 0) + " of " + num(rules.wait_s, 0) + " s · " + along, buttons: [["follows", "Person follows", true]] };
    case "not_following": return { ...base, kind: "warn", title: "The person is not following", line: capital((r.note || "").replace(/^The person is not following: /, "")) + ". Cerber stays here.",
      buttons: [["back", "Go back to the person", true], ["on", "Go on anyway", false], ["end", "End", false]] };
    case "going_back": return { ...base, kind: "warn", title: "Going back to the person", line: "Along the path, looking · " + along, buttons: [["follows", "Person follows", true]] };
    case "at_exit": return { ...base, kind: "done", title: "At the exit: " + exit, line: "Cerber stopped " + num(rules.short_m) + " m before it · " + num(r.seconds, 0) + " s · " + r.legs_done + (r.legs_done === 1 ? " leg" : " legs"), buttons: [["clear", "Done", true]] };
    case "ended": return { ...base, kind: "idle", title: "Lead ended", line: capital(r.reason || "stopped") + " · after " + num(r.seconds, 0) + " s", buttons: [["clear", "Done", true]] };
    default: return off("");
  }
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
