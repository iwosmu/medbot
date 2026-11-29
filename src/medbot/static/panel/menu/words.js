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
const WARN = new Set(["twin.rejected", "twin.blocked", "battery.low", "signal.low", "search.found", "lead.person_not_seen", "lead.refused", "lead.paused", "find.received"]);
const SEARCH_STOPPED = { operator: "stopped by the operator", blocked: "stopped: the way is blocked", silent: "stopped: no page was watching", replaced: "replaced by a new start", map: "stopped: a new map came" };
// What only the simulation writes today. Each line says "source": "sim" since 2026-11-28; an older line
// of these kinds has no source and is the simulation's all the same. A line that names another source
// (one day: the robot's own battery) is not called simulated.
const SIMULATED = /^(twin\.|search\.|explore\.|recovery\.|battery\.low$|signal\.low$)/; // explore.: lines of the old exploration; a lead's lines always say their source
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
// Events whose sentence says no place: the area they carry would read as if it were about something else.
// No " · in …" for these: a removed thing is nowhere now; the simulated search's "area" is its scope ("room" or "building").
const NO_AREA = new Set(["place.removed", "incident.deleted"]);

export function createTeller(labelOf = plain) {
  const names = new Map();

  function sentence(kind, data) {
    const d = isObject(data) ? data : {};
    const known = d.id != null ? names.get(d.id) : undefined;
    // The log is kept and taken away as a file: a line of the simulation says so in its own words.
    const sim = isSimulated(kind, d), cerber = sim ? "Simulated Cerber" : "Cerber";
    const search = !sim ? "Real Cerber's search" : d.area === "building" ? "Simulated exploration" : "Simulated search";
    const lead = sim ? "Simulated lead" : "Real Cerber's lead";
    switch (kind) {
      case "mission.started": return "Mission started";
      case "map.changed": return d.from === "floor" ? "The panel shows " + (d.floor_name || "another floor") + " now" : "New map from the phone" + (d.map ? ": " + d.map : "");
      case "incident.created": return d.source === "sim" ? (d.name || "An injured person") + " (simulated) reported by the simulated search" : (d.name || "A tag") + " placed";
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
      case "recovery.bumped": return cerber + " walk back stopped by a wall at " + place(d.x, d.y);
      case "recovery.state": return cerber + " link-loss: " + plain(d.state) + (d.leg ? " (leg " + d.leg + ")" : "") + (d.reason ? " · " + d.reason : "");
      // A real walk (medbot --allow-walk): the robot itself moved. Each line says "source": "real".
      case "walk.planned": return "Real Cerber: walk planned to " + place(d.x, d.y) + ", " + num(d.length_m) + " m";
      case "walk.refused": return "Real Cerber: " + (d.turn ? "turn" : "walk") + " refused" + (d.reason ? ": " + d.reason : "");
      case "walk.turn": return "Real Cerber turns on the spot to look back";
      case "walk.started": return "Real Cerber started walking, " + num(d.length_m) + " m" + (d.checked_by_odometry ? "" : ", no odometry to check against");
      case "walk.ended": return "Real Cerber " + (WALK_ENDED[d.outcome] || "stopped") + (d.outcome !== "arrived" && d.reason ? ": " + d.reason : "") + (typeof d.walked_m === "number" ? ", walked " + num(d.walked_m, 2) + " m" : "")
        + (d.check && typeof d.check.phone_m === "number" ? " (phone " + num(d.check.phone_m, 2) + " m, odometry " + num(d.check.odom_m, 2) + " m)" : "");
      case "walk.odom_scale": return "Real Cerber: the odometry reads " + d.percent + " % of the phone over a straight " + num(d.phone_m, 2) + " m"
        + (typeof d.suggest === "number" ? " (now --robot-odom-scale " + d.scale + "; " + d.suggest + " would match the phone; not applied)" : "");
      case "walk.odom_placed": return "Real Cerber: the odometry placed from the phone again after the walk" + (typeof d.gap_m === "number" ? " (they were " + num(d.gap_m, 2) + " m apart)" : "");
      case "walk.warning": return "Real Cerber: " + (d.reason || "the phone and the odometry disagree") + " (the walk uses the odometry: a warning, not a stop)";
      case "walk.holding": return "Real Cerber holds: " + (d.why || "a gap in the link") + "; it stands and goes on by itself within " + num(d.limit_s) + " s";
      case "walk.resumed": return "Real Cerber goes on after " + num(d.seconds) + " s with " + (d.after || "a gap");
      case "walk.odom_kept": return "Real Cerber: the odometry not placed again" + (d.reason ? ": " + d.reason : "");
      // The search (docs/search.md): the simulated one (twin/search.py), or the real robot's (search/real.py, "source": "real").
      case "search.planned": return search + " planned: " + d.viewpoints + (d.viewpoints === 1 ? " viewpoint, " : " viewpoints, ") + percent(d.covered) + " of the floor in view";
      case "search.refused": return search + " refused" + (d.reason ? ": " + d.reason : "");
      case "search.skipped": return search + ": a viewpoint left out" + (d.reason ? ": " + d.reason : "");
      case "search.started":
        if (d.area === "building") {
          const limit = typeof d.budget_s === "number" ? num(d.budget_s, 0) + " s" : "until reachable floor is searched";
          return search + " of the building started (" + (d.strategy === "nearest" ? "nearest first" : "most new floor a second") + ", " + limit + ")";
        }
        return search + " started: " + d.viewpoints + (d.viewpoints === 1 ? " viewpoint, " : " viewpoints, ") + percent(d.covered) + " of the floor in view";
      case "search.paused": return search + " paused: the simulated link is gone, the watchdog has Cerber";
      case "search.resumed": return search + (d.walked_back ? ": Cerber was walked back, it goes back to report" : " goes on");
      case "search.found": return search + " found a person at " + place(d.x, d.y) + ", within " + num(d.radius) + " m";
      case "search.returning":
        if (!sim) return "Real Cerber goes back, to " + place(d.x, d.y) + (d.to ? " (" + d.to + ")" : "");
        if (typeof d.metres === "number" && d.metres < HERE_M) return "Simulated Cerber reports from where it stands (simulated signal " + num(d.dbm, 0) + " dBm)";
        return "Simulated Cerber goes back to report, to " + place(d.x, d.y) + (d.to === "signal" ? " (simulated signal " + num(d.dbm, 0) + " dBm)" : " (its start)");
      case "search.approaching": return "Real Cerber walks to the person: it will stop " + num(d.keep_m) + " m short, at " + place(d.x, d.y);
      case "search.approached":
        if (d.outcome === "arrived") return "Real Cerber stands by the person" + (typeof d.at_m === "number" ? ", " + num(d.at_m) + " m from where it saw the person" : "");
        return "Real Cerber stopped on its way to the person" + (typeof d.at_m === "number" ? ", " + num(d.at_m) + " m away" : "") + (d.reason ? ": " + d.reason : "");
      case "search.reported": return (sim ? "Simulated injured person reported" : "Injured person reported") + (typeof d.held_s === "number" ? ", " + num(d.held_s, 0) + " s after the find" : "");
      case "search.returned": return search + " done in " + num(d.seconds, 0) + " s: " + (d.found ? "person found and reported" + (d.at_person ? ", Cerber stays near the person" : "") : "nobody found");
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
      case "lead.paused": return lead + " paused: " + (d.why || "the link was lost");
      case "lead.resumed": return d.walked_back ? lead + ": the link is back; the watchdog walked Cerber back" : lead + " goes on" + (d.how ? ": " + d.how.replace(/^the operator: /, "") : "");
      case "lead.arrived": return lead + ": at the exit" + (d.exit ? ", " + d.exit : "");
      case "lead.ended": return lead + (d.reason === "at the exit" ? " done in " + num(d.seconds, 0) + " s" : " ended: " + (d.reason || "stopped"));
      // What the phone gathered about a person while there was no connection (src/medbot/phonefind.py). Counts, never words.
      case "find.received": {
        const answers = d.scene_turns === 1 ? "1 answer" : (Number(d.scene_turns) || 0) + " answers";
        const pictures = d.pictures === 1 ? "1 picture" : (Number(d.pictures) || 0) + " pictures";
        const where = !d.placed ? ". Not on the map: " + (d.no_place || "its place is not known")
          : d.no_tag ? ". Its place is known, but no tag was made: " + d.no_tag : ", tagged on the map";
        return "Person found with no connection: " + answers + ", " + pictures + where;
      }
      case "battery.low": return (sim ? "Simulated battery" : "Battery") + " under 20 %";
      case "signal.low": return (sim ? "Simulated signal" : "Signal") + " is weak";
      default: return capital(plain(kind)) || "Something happened";
    }
  }

  // {seq, time, text, warn, sim} for one event.
  return function tell(event) {
    const d = isObject(event.data) ? event.data : {};
    if (event.kind === "incident.created" && d.id != null) names.set(d.id, d.name);
    // A point in a named room (src/medbot/areas.py adds "area" to an event with x, y): "Injured person 1 placed · in Kitchen".
    const text = sentence(event.kind, event.data) + (typeof d.area === "string" && d.area && !NO_AREA.has(event.kind) && !String(event.kind).startsWith("search.") ? " · in " + d.area : "");
    // After the sentence: "Renamed to …" and what follows use the new name.
    if (event.kind === "incident.updated" && d.id != null) {
      const renamed = changedIn(d).name || (isObject(d.changed) && d.name);
      if (renamed) names.set(d.id, renamed);
    }
    const warn = WARN.has(event.kind) || event.kind === "search.paused" || (event.kind === "twin.stopped" && ["blocked", "silent", "link"].includes(d.reason))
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
    recovery: "The simulated watchdog holds Cerber after a lost link: answer it first.",
    link: "The simulated link is down: the mission starts only with it.",
  }[reason] || "The search could not start.";
}

// The search card of the menu, from the twin's "search" report (state.twin.search), or null for none yet.
// One mission with two starts: "room" is Search this room, "building" is Explore the building.
// {kind, title, line, find, report, progress, start}: kind is the mode's dot (idle, live, warn, done);
// start: the two start buttons are shown (no mission under way).
export function searchWords(s) {
  const ready = { kind: "idle", title: "Ready", line: "A room search visits the map's viewpoints. Exploring follows open passages and checks the floor by camera. A find is reported where the signal is good.", find: null, report: null, progress: null, start: true };
  if (!isObject(s)) return ready;
  const building = s.area === "building", e = building && isObject(s.explore) ? s.explore : null;
  const what = building ? "Exploration" : "Search";
  const n = Array.isArray(s.points) ? s.points.length : 0;
  const f = isObject(s.find) ? s.find : null;
  const to = isObject(s.report_to) ? s.report_to : null;
  const find = f ? "Simulated person at " + place(f.x, f.y) + " m, within " + num(f.radius) + " m · " + (f.how === "depth" ? "range from depth" : "range from the foot point") : null;
  const report = s.reported ? "Reported as a simulated Injured person at " + num(s.reported.at_s, 0) + " s"
    : f ? "Held on the robot until the simulated signal is " + num(s.report_dbm, 0) + " dBm or better" : null;
  const here = to && typeof to.metres === "number" && to.metres < HERE_M;
  const back = here ? "where it stands: the simulated signal is " + num(to.dbm, 0) + " dBm" : to ? place(to.x, to.y) + (to.why === "signal" ? ", the nearest place with " + num(to.dbm, 0) + " dBm" : ", its start: the signal is good everywhere or nowhere") : "";
  const time = num(s.seconds, 0) + " s";
  const coverage = e && isObject(e.coverage) ? e.coverage : null;
  const searched = coverage
    ? "Camera searched " + num(coverage.searched_m2, 2) + " of " + num(coverage.reachable_m2, 2) + " m² of reachable floor · " + num(coverage.remaining_m2, 2) + " m² left"
    : e ? "Camera searched " + num(e.searched_m2) + " m²" : "";
  const limit = e && typeof e.budget_s === "number" ? " · " + num(e.budget_s, 0) + " s limit" : "";
  const disconnected = coverage && coverage.disconnected_m2 > 0 ? " · " + num(coverage.disconnected_m2) + " m² disconnected from start" : "";
  const explored = e ? searched + disconnected + " · LiDAR mapped " + num(e.seen_m2) + " m²" + limit : "";
  const why = typeof s.why_back === "string" && s.why_back ? s.why_back : "";
  switch (s.phase) {
    case "starting": case "walking": case "looking":
      if (building) return { kind: "live", title: s.phase === "looking" ? "Looking round" : "Exploring", find, report, line: explored + " · " + time,
        progress: coverage ? coverage.fraction : null, start: false };
      return { kind: "live", title: s.phase === "looking" ? "Looking round" : "Searching", find, report,
        line: "Viewpoint " + Math.min(n, (s.next ?? 0) + 1) + " of " + n + " · " + percent(s.covered) + " of the floor in view · " + time,
        progress: n ? Math.min(1, (s.next ?? 0) / n) : null, start: false };
    case "facing":
      return { kind: "warn", title: "Person seen: turning to it", find, report, line: "For the phone's depth reading: the range from the foot point alone is poor far away · " + time, progress: null, start: false };
    case "paused":
      return { kind: "warn", title: "Paused: the watchdog has Cerber", find, report,
        line: "The simulated link is gone. The mission waits for the walk back and the answer on the link-loss card: it goes on, or goes back to report after a walk back. Stop ends it · " + time, progress: null, start: false };
    case "returning":
      return { kind: f ? "warn" : "live", title: f ? (here ? "Person found: reporting" : "Person found: going back to report") : building ? "Returning to report" : "Nobody found: going back", find, report,
        line: (here ? "From " : "To ") + back + (why && !f ? " · " + why : "") + " · " + time + (explored ? " · " + explored : ""), progress: null, start: false };
    case "done":
      return { kind: f ? "warn" : "done", title: f ? "Person found and reported" : coverage ? (coverage.complete ? "Reachable floor searched" : "Exploration ended with floor still to search") : "Nobody found", find, report,
        line: "Done in " + time + (building && !f && why ? ": " + why : "") + (to ? (here ? " · reported from " : " · back at ") + back : "") + (explored ? " · " + explored : ""), progress: null, start: true };
    case "stopped":
      return { kind: "idle", title: what + " stopped", find, report, line: capital(SEARCH_STOPPED[s.reason] || "stopped") + " · after " + time + (explored ? " · " + explored : ""), progress: null, start: true };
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
    return { kind: "idle", title: "Ready", line: "Cerber walks a person slowly to the nearest exit and checks that they follow.",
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
    case "not_following": return { ...base, kind: "warn", title: r.walked_back ? "Cerber was walked back" : "The person is not following",
      line: r.walked_back ? "The link was lost and the watchdog walked Cerber back. Cerber stays here." : capital((r.note || "").replace(/^The person is not following: /, "")) + ". Cerber stays here.",
      buttons: [["back", "Go back to the person", true], ["on", "Go on anyway", false], ["end", "End", false]] };
    case "going_back": return { ...base, kind: "warn", title: "Going back to the person", line: "Along the path, looking · " + along, buttons: [["follows", "Person follows", true]] };
    case "paused": return { ...base, kind: "warn", title: "Paused: the link was lost", line: "The watchdog has Cerber. The lead goes on when the person answers · " + along, buttons: [["end", "End the lead", false]] };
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

// --- the menu's rows and lines (menu/search.js, lead.js, links.js) -----------------------------------

// The header's links: "1 link up, 5 not set up" (GET /api/links' "links").
export function linksWords(links) {
  const n = (s) => (Array.isArray(links) ? links : []).filter((i) => i && i.state === s).length;
  return n("up") + (n("up") === 1 ? " link up" : " links up") + (n("off") ? ", " + n("off") + " not set up" : "");
}

// The state at the right of a search row: the running (or last) mission's in its own row, "Ready" in the other.
export function searchRowState(w, area, row) {
  if (area !== row) return "Ready";
  return w.title + (w.progress === null || w.progress === undefined ? "" : " " + Math.round(100 * w.progress) + " %");
}

// The state at the right of the Lead to safety row: short. Why it cannot start goes under the row.
export function leadRowState(w) {
  if (!w.off) return w.title;
  return w.buttons.some(([what, , , off]) => what === "plan" && off) ? "No exit on the map" : "Off";
}
