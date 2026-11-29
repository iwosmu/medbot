// The panel's one way to the server: REST, /ws/twin, and a mock of both.
// It fills `state` (state.js) and sends the events; nothing else writes there.
// docs/panel/CONTRACTS.md §4 to §6 say what the server speaks.
//
// /panel?mock=1 asks the server for nothing: a small built-in room, a twin
// that turns and walks a straight line to each click, incidents kept in
// memory. The menu, the scene and the robot are built and shown against it.
//
// For the scene, in both modes `state.map` has two addresses to fetch():
//   state.map.cells     one byte for each cell, the top row first: 0 not seen, 1 floor seen, 2 in the way
//   state.map.walkable  the same shape: 0 not allowed, 1 allowed, 2 allowed and in the robot's area
// `new Uint8Array(await (await fetch(address)).arrayBuffer())` gives the bytes
// (the browser unpacks the server's gzip; the mock's are blob: addresses).
// `state.robot` has no event of its own: it is there before the first `twin`.
//
// The real robot. When medbot runs with --robot-odom, /api/pose has a "robot" block: the
// robot's own leg odometry, placed on the map. Then `state.odom` is that block, asked for
// about 7 times a second; without the option it stays null and nothing is asked again.
// placeRobot and placeRobotFromPhone place it on the map. They only tell medbot where the
// robot stands: nothing goes to the robot.
//
// Real walks (medbot --allow-walk, src/medbot/nav/walk.py). `state.walk` is /api/walk's
// "walk", then each message of /ws/walk. planWalk asks for a plan (nothing moves); goWalk
// starts that plan over /ws/walk, and this page must stay connected while it walks: the
// socket pings once a second, and medbot stops the walk when it closes. stopWalk stops it.
// stopAll (Stop and Space) stops the twin and the real walk and sends POST /api/walk/stop each time:
// that route always sends the real robot a stop (with no walk too), so no stop depends on state.walk.
// This file opens /ws/walk only when medbot allows real walks, and never /ws/drive.
//
// This is a simulation and a viewer. This file never opens /ws/drive: one
// tab drives the real robot at a time, and the panel would lock teleop out.

import { state, emit } from "./state.js";

const MOCK = new URLSearchParams(location.search).has("mock");

function set(name, value) {
  state[name] = value;
  emit(name, value);
}
const say = (text, kind = "info") => emit("say", { text, kind });
const byCreated = (a, b) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0);

// A changed incident keeps its place: `created_at` counts whole seconds, and two tags made in the
// same second must not change places in the list each time one of them is edited.
function putIncident(incident) {
  const next = state.incidents.slice(), at = next.findIndex((i) => i.id === incident.id);
  if (at < 0) next.push(incident);
  else next[at] = incident;
  set("incidents", next.sort(byCreated)); // the sort keeps the order of equals
}
function dropIncident(id) {
  set("incidents", state.incidents.filter((i) => i.id !== id));
  if (state.selected === id) set("selected", null);
}

// --- the server ---------------------------------------------------------------

function real() {
  let ws = null;
  let gotoId = 0;
  let lastSeq = 0;

  async function ask(method, path, body) {
    const r = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
    if (!r.ok) {
      let why = "";
      try { why = (await r.json()).detail || ""; } catch { /* no JSON in the answer */ }
      throw new Error(why ? String(why) : path + " answered " + r.status);
    }
    return r.status === 204 ? null : r.json();
  }

  // A part that does not load leaves its place in `state` as it was, and the operator reads why.
  async function load(name, path, pick) {
    try {
      set(name, pick(await ask("GET", path)));
    } catch (e) {
      say("Could not load " + name + ": " + e.message, "warn");
    }
  }
  async function loadIncidents() {
    await load("incidents", "/api/incidents", (j) => j.incidents.slice().sort(byCreated));
    // Another tab may have deleted the one that is open here.
    if (state.selected !== null && !state.incidents.some((i) => i.id === state.selected)) set("selected", null);
  }

  // The mission log, from where we are to its end. When another tab changed an incident, its event tells us to look.
  // One pull at a time: two that ask from the same place would write the same lines twice.
  let pulling = false, again = false, soonTimer = 0;
  async function pullEvents() {
    if (pulling) { again = true; return; }
    pulling = true;
    try {
      let fresh = [];
      for (let page = 0; page < 50; page++) {
        const { events } = await ask("GET", "/api/events?after=" + lastSeq + "&limit=200");
        if (!events.length) break;
        fresh = fresh.concat(events);
        lastSeq = events[events.length - 1].seq;
        if (events.length < 200) break;
      }
      if (fresh.length) {
        set("events", state.events.concat(fresh));
        if (fresh.some((e) => String(e.kind).startsWith("incident."))) await loadIncidents();
      }
    } catch { /* the next pull tries again */ }
    pulling = false;
    if (again) { again = false; pullEvents(); }
  }
  // Something just happened that the log has a line for: read it now, not at the next round.
  function pullSoon() {
    clearTimeout(soonTimer);
    soonTimer = setTimeout(pullEvents, 120);
  }

  // The map can change while the page is open: a scan from the phone makes a new one, and medbot says "map"
  // on /ws/twin (and its version in each hello). The page loads the map and the cloud again; the scene then
  // loads the model. "model" says the model beside the map was made after it: the scene fetches it again.
  let mapAsk = 0;
  async function reloadMap() {
    const ask = ++mapAsk, before = state.map && state.map.name;
    let map, cloud;
    try {
      [map, cloud] = await Promise.all([ask_("/api/map", (j) => j.map && { ...j.map, walkable: "/api/twin/walkable" }), ask_("/api/map/cloud", (j) => j.cloud)]);
    } catch (e) {
      say("Could not load the new map: " + e.message, "warn");
      return;
    }
    if (ask !== mapAsk) return; // a newer one came meanwhile
    set("cloud", cloud);
    set("map", map);
    const aFloor = map && state.floors && state.floors.floors.some((f) => f.map.name === map.name); // a floor switch says so itself (floors.js)
    if (map && map.name !== before && !aFloor) say("New map from the phone: " + (map.display_name || map.name) + ". The model follows when it is made.");
  }
  const ask_ = async (path, pick) => pick(await ask("GET", path));
  function mapSaid(version, model) {
    if (!state.map) { if (version) reloadMap(); return; }
    if (typeof version === "number" && version !== state.map.version) reloadMap();
    else if (typeof model === "number" && model !== state.map.model_rev) {
      state.map = { ...state.map, model_rev: model };
      emit("model", model);
    }
  }

  function connect() {
    // wss when the page itself came over TLS, as the drive page does; today medbot serves http on 127.0.0.1 only.
    ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}` + "/ws/twin");
    ws.onopen = () => set("online", true);
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      if (m.t === "hello") {
        state.robot = m.robot;
        set("spacePeople", Array.isArray(m.hidden_people) ? m.hidden_people : []); // the space's test people, for the Hidden people layer
        mapSaid(m.map, m.model); // a tab that missed a "map" while its socket was closed catches up here
        // A new socket, perhaps to a medbot that was started again: its twin stands still until it says
        // otherwise. A walk under way comes next, as a "path" of its own.
        if (state.path) set("path", null);
        pullSoon();
      } else if (m.t === "state") set("twin", m);
      else if (m.t === "recovery") { const { t, ...recovery } = m; set("recovery", recovery); pullSoon(); }
      else if (m.t === "path") { set("path", m); pullSoon(); }
      else if (m.t === "rejected") { emit("rejected", m); pullSoon(); }
      else if (m.t === "map") { mapSaid(m.version, m.model); pullSoon(); }
      else if (m.t === "model") mapSaid(state.map ? state.map.version : null, m.model);
      else if (m.t === "stopped") {
        if (m.reason !== "replaced") set("path", null); // replaced: the new path is the one to show
        emit("stopped", m);
        pullSoon();
      }
    };
    ws.onclose = (e) => {
      if (state.online) set("online", false);
      if (e.code === 4403) say("The server refused this page: open it at 127.0.0.1 and medbot's port.", "warn");
      else setTimeout(connect, 2000); // medbot stopped, or this tab read too slowly: try again
    };
  }

  function tell(msg, quiet = false) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
      return true;
    }
    if (!quiet) say("The twin is offline.", "warn");
    return false;
  }

  async function change(what, method, path, body) {
    try {
      const answer = await ask(method, path, body);
      pullSoon(); // the change's line in the mission log
      return answer;
    } catch (e) {
      say("Could not " + what + ": " + e.message, "warn");
      return null;
    }
  }

  // The real robot's odometry (--robot-odom). One question at a time; a failed one sets the same block
  // again, so the page sees its age grow (odom.js) and draws it as stale.
  const POSE_MS = 150;
  let phone = false, phonePose = null;
  function takePose(j) {
    phone = !!(j.phone && j.phone.state && j.phone.state !== "waiting"); // a phone pose came: "From the phone" can be tried
    phonePose = j.phone || null;
    if (j.robot) set("odom", { ...j.robot, heard_at: performance.now(), phone });
  }
  async function pullPose() {
    try { takePose(await ask("GET", "/api/pose")); } catch { if (state.odom) set("odom", state.odom); }
    setTimeout(pullPose, POSE_MS);
  }
  // Real walks: the socket opens only when medbot allows them (--allow-walk).
  let walkWs = null;
  function note(text) { state.walkNote = text; emit("walk", state.walk); }
  function connectWalk() {
    walkWs = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}` + "/ws/walk");
    walkWs.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      if (m.t === "walk") { const { t, ...walk } = m; set("walk", walk); }
      else if (m.t === "refused") { note(m.reason); say("Could not start the walk: " + m.reason, "warn"); pullSoon(); }
    };
    walkWs.onclose = (e) => {
      walkWs = null;
      if (e.code === 4403) say("The server refused this page's walk socket: open it at 127.0.0.1 and medbot's port.", "warn");
      else setTimeout(connectWalk, 2000);
    };
  }
  function tellWalk(msg) {
    if (walkWs && walkWs.readyState === WebSocket.OPEN) { walkWs.send(JSON.stringify(msg)); return true; }
    return false;
  }

  async function placed(what, path, body) {
    const answer = await change(what, "POST", path, body);
    if (answer && answer.robot) set("odom", { ...answer.robot, heard_at: performance.now(), phone });
    return !!answer;
  }

  return {
    async start() {
      let pose = null, walk = null;
      await Promise.all([
        ask("GET", "/api/walk").then((j) => { walk = j.walk; }, () => {}), // no answer: a medbot from before real walks
        ask("GET", "/api/pose").then((j) => { pose = j; }, () => {}), // no answer: a medbot from before --robot-odom, or none

        load("map", "/api/map", (j) => j.map && { ...j.map, walkable: "/api/twin/walkable" }),
        load("cloud", "/api/map/cloud", (j) => j.cloud),
        load("types", "/api/incident-types", (j) => j),
        load("wifi", "/api/wifi", (j) => j.wifi),
        ask("GET", "/api/twin/recovery").then((j) => set("recovery", j), () => {}),
        loadIncidents(),
        pullEvents(),
      ]);
      if (pose && pose.robot) {
        takePose(pose);
        setTimeout(pullPose, POSE_MS);
      }
      if (walk) {
        set("walk", walk);
        if (walk.allowed) {
          connectWalk();
          setInterval(() => tellWalk({ t: "ping" }), 1000); // medbot ends a walk whose page says nothing for 3 s
        }
      }
      connect();
      // Pings only keep a proxy from closing a quiet socket. The twin does not count them: it stops
      // a walk 3 s after the last socket closed, and a hidden tab, which sends them late, stops nothing.
      setInterval(() => tell({ t: "ping" }, true), 1000);
      setInterval(pullEvents, 2000);
      setInterval(async () => { try { set("wifi", (await ask("GET", "/api/wifi")).wifi); } catch { /* keep the last one */ } }, 10000);
    },
    async planWalk(x, y) {
      note(null);
      try {
        const answer = await ask("POST", "/api/walk/plan", { x, y });
        set("walk", answer.walk);
      } catch (e) {
        note(e.message);
      }
      pullSoon();
    },
    goWalk(id) {
      note(null);
      if (!tellWalk({ t: "go", id })) note("the walk socket is closed: wait a moment and try again");
    },
    async stopWalk() {
      if (tellWalk({ t: "stop" })) return;
      try { await ask("POST", "/api/walk/stop"); } catch (e) { say("Could not stop the walk: " + e.message, "warn"); }
    },
    // Stop and Space: every stop this page has, each time, whatever state.walk says. The twin's, the real
    // walk's over /ws/walk, and POST /api/walk/stop, which always sends the robot a stop: with no walk
    // too, and with --fleet with no sign-in or verification left (it is one of app's stop routes). A stop
    // too many costs nothing; one that waits for this page to know of a real walk can be lost.
    async stopAll() {
      tell({ t: "stop" }, true);
      tellWalk({ t: "stop" });
      try { await ask("POST", "/api/walk/stop"); } catch (e) { say("Could not send the robot a stop: " + e.message, "warn"); }
    },
    async forgetWalk() {
      note(null);
      try { set("walk", (await ask("DELETE", "/api/walk/plan")).walk); } catch { /* the next message says how it is */ }
    },
    // "The robot is here". A real walk steers by the pose of the phone fixed on the robot, so the same click places
    // that phone too when it sends a pose and did not place itself from a saved place: one step, not a second page.
    // ASSUMED: the phone sits at the robot's centre and looks forward (--phone-mount 0,0,0, the default).
    async placeRobot(x, y, heading) {
      const ok = await placed("place the robot", "/api/pose/robot/alignment", { x, y, heading });
      const p = phonePose;
      if (ok && p && (p.state === "ok" || p.state === "limited") && p.placed_by !== "place") {
        try {
          await ask("POST", "/api/pose/alignment", { x, y, heading, session: p.session });
          say("The phone on the robot is placed there too.");
        } catch (e) {
          say("The robot is placed. Could not place the phone: " + e.message, "warn");
        }
      }
      return ok;
    },
    placeRobotFromPhone: () => placed("place the robot from the phone", "/api/pose/robot/alignment/phone"),
    // Lead to safety (docs/lead.md). The simulated Cerber: POST /api/twin/lead. The real one (--allow-lead): the plan
    // over REST, the confirm over /ws/walk (this page then owns every leg, as for a walk), the buttons over REST.
    // Resolves to the answer: a lead report, or {t: "rejected", detail} with why not.
    async lead(body, real) {
      try {
        if (!real) return await ask("POST", "/api/twin/lead", body);
        if (body.do === "go") {
          if (!tellWalk({ t: "lead", id: body.id })) return { t: "rejected", detail: "the walk socket is closed: wait a moment and try again" };
          return { t: "lead" };
        }
        const answer = await ask("POST", body.do === "plan" ? "/api/lead/plan" : "/api/lead/do", body);
        if (answer && answer.walk) set("walk", answer.walk);
        return { t: "lead", ...(answer && answer.walk ? answer.walk.lead : {}) };
      } catch (e) {
        return { t: "rejected", detail: e.message };
      } finally {
        pullSoon();
      }
    },
    goto: (x, y) => tell({ t: "goto", id: ++gotoId, x, y }),
    stop: () => tell({ t: "stop" }),
    search: (opts = {}) => tell({ ...opts, t: "search" }),
    teleport: (x, y, yaw) => tell({ t: "teleport", x, y, yaw }),
    setScale: (value) => tell({ t: "scale", value }),
    async setRecovery(opts = {}) {
      const answer = await change("update link-loss simulation", "POST", "/api/twin/recovery/config", opts);
      if (answer) set("recovery", answer);
      return answer;
    },
    async resumeRecovery() {
      const answer = await change("stay here", "POST", "/api/twin/recovery/resume", {});
      if (answer) set("recovery", answer);
      return answer;
    },
    async probeRecovery(vx, vy, seconds = 3) {
      const answer = await change("look for connection", "POST", "/api/twin/recovery/probe", { vx, vy, seconds });
      if (answer) set("recovery", answer);
      return answer;
    },
    async createIncident({ type, x, y, name }) {
      const incident = await change("add the tag", "POST", "/api/incidents", name ? { type, x, y, name } : { type, x, y });
      if (incident) putIncident(incident);
      return incident;
    },
    async updateIncident(id, patch) {
      const incident = await change("change the tag", "PATCH", "/api/incidents/" + encodeURIComponent(id), patch);
      if (incident) putIncident(incident);
      return incident;
    },
    async deleteIncident(id) {
      // null is also a good answer here (204), so ask() is called directly.
      try { await ask("DELETE", "/api/incidents/" + encodeURIComponent(id)); } catch (e) { return say("Could not remove the tag: " + e.message, "warn"), false; }
      dropIncident(id);
      pullSoon();
      return true;
    },
  };
}

// --- the mock: no server data ---------------------------------------------------

// The room of tests/room.py as a map would show it, 5 x 4 m, in 5 cm cells:
//
//   y=4 +--------+---------------------------+
//       |cabinet |               : table :   |      the cabinet: its two faces in the way, not seen inside
//   2.8 +--------+               : 4 legs:   |      the table: only its legs are in the robot's cut
//       |      [low box]                     |      the low box: under the cut, so a patch not seen
//   y=0 +------------------------+  door  +--+      the door: 3.4 to 4.3, a little floor past it
//       x=0                                 x=5
const ROOM = { name: "mock room", width: 120, height: 110, resolution: 0.05, origin: [-0.5, -1.0, 0] };
const ROBOT = { radius: 0.4, length: 0.61, width: 0.37, v_max: 0.3, w_max: 0.5 };
const SNAP_M = 0.75;
const KEEP_M = 0.6; // from a Blocked path tag, as the twin's params.BLOCKED_KEEP_M
// Made up for the mock. The twin's own numbers are in src/medbot/twin/params.py.
const BATTERY = { capacity_wh: 126, standing_w: 45, walking_w_per_mps: 100 };
const TYPES = [
  { type: "fire", label: "Fire", plural: "Fires" },
  { type: "casualty", label: "Injured person", plural: "Injured people" },
  { type: "hazard", label: "Hazard", plural: "Hazards" },
  { type: "blocked", label: "Blocked path", plural: "Blocked paths" },
  { type: "access_point", label: "Access point", plural: "Access points" },
  { type: "note", label: "Note", plural: "Notes" },
];

function mock() {
  const { width: W, height: H, resolution: RES, origin: [OX, OY] } = ROOM;
  const centre = (c, r) => [OX + (c + 0.5) * RES, OY + (H - r - 0.5) * RES];
  const cellAt = (x, y) => [Math.floor((x - OX) / RES), H - 1 - Math.floor((y - OY) / RES)];
  const inside = (c, r) => c >= 0 && c < W && r >= 0 && r < H;

  const cells = new Uint8Array(W * H); // 0: not seen
  function fill(x0, x1, y0, y1, kind) {
    for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) {
      const [x, y] = centre(c, r);
      if (x > x0 && x < x1 && y > y0 && y < y1) cells[r * W + c] = kind;
    }
  }
  fill(-0.1, 5.1, -0.1, 4.1, 2);   // the walls, 10 cm thick
  fill(0, 5, 0, 4, 1);             // the floor
  fill(3.4, 4.3, -0.6, 0, 1);      // the door, and a little floor past it
  fill(0, 0.6, 2.8, 4, 0);         // the cabinet: not seen inside,
  fill(0.55, 0.6, 2.8, 4, 2);      //   its two faces in the way
  fill(0, 0.6, 2.8, 2.85, 2);
  for (const x of [3.4, 4.55]) for (const y of [2.6, 3.35]) fill(x, x + 0.05, y, y + 0.05, 2); // the table's legs
  fill(1.0, 1.4, 0.5, 0.9, 0);     // the low box

  // Allowed: a floor cell with nothing but floor within the robot's radius.
  const reach = Math.ceil(ROBOT.radius / RES);
  const walkable = new Uint8Array(W * H);
  for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) {
    if (cells[r * W + c] !== 1) continue;
    let free = true;
    for (let dr = -reach; dr <= reach && free; dr++) for (let dc = -reach; dc <= reach; dc++) {
      if (Math.hypot(dr, dc) * RES >= ROBOT.radius) continue;
      if (!inside(c + dc, r + dr) || cells[(r + dr) * W + c + dc] !== 1) { free = false; break; }
    }
    if (free) walkable[r * W + c] = 1;
  }

  // The nearest cell of `kind` in `grid` to a point, or null when none is within `within` metres.
  function nearest(grid, kind, x, y, within = Infinity) {
    let best = null, bestD = within;
    for (let r = 0; r < H; r++) for (let c = 0; c < W; c++) {
      if (grid[r * W + c] !== kind) continue;
      const [cx, cy] = centre(c, r), d = Math.hypot(cx - x, cy - y);
      if (d <= bestD) { best = { x: cx, y: cy, c, r }; bestD = d; }
    }
    return best;
  }

  // The robot starts on the allowed cell nearest to map (0, 0); what it can reach from there is its area: 2.
  const home = nearest(walkable, 1, 0, 0);
  const todo = [[home.c, home.r]];
  walkable[home.r * W + home.c] = 2;
  while (todo.length) {
    const [c, r] = todo.pop();
    for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) {
      const at = (r + dr) * W + c + dc;
      if (inside(c + dc, r + dr) && walkable[at] === 1) { walkable[at] = 2; todo.push([c + dc, r + dr]); }
    }
  }

  const twin = { x: home.x, y: home.y, yaw: Math.PI / 2, v: 0, w: 0, mode: "idle", goal: null, pathId: null, odometer: 0, scale: 1, ts: 0, seq: 0, usedWh: 0, averageW: BATTERY.standing_w };
  let gotoId = 0, eventSeq = 0, incidentSeq = 0;
  const now = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");
  const round = (v, n = 3) => +v.toFixed(n);
  const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a)); // an angle, as -pi to pi

  // What the mock twin does says "source": "sim", as the server's twin writes it; the tags are the operator's own.
  function log(kind, data) {
    const sim = kind.startsWith("twin.");
    set("events", state.events.concat({ seq: ++eventSeq, ts: now(), kind, data: sim ? { ...data, source: "sim" } : data }));
  }

  // The signal model of CONTRACTS.md §4, from the Access point tag (else the start) to the robot.
  function signal() {
    const ap = state.incidents.find((i) => i.type === "access_point") || home;
    const d = Math.hypot(twin.x - ap.x, twin.y - ap.y);
    let walls = 0, inWall = false;
    for (let i = 0, n = Math.ceil(d / (RES / 2)); i <= n; i++) {
      const t = n ? i / n : 0;
      const [c, r] = cellAt(ap.x + (twin.x - ap.x) * t, ap.y + (twin.y - ap.y) * t);
      const wall = inside(c, r) && cells[r * W + c] === 2;
      if (wall && !inWall) walls++;
      inWall = wall;
    }
    const counted = Math.min(walls, 3); // walls cost 15 dB at most
    const rssi = Math.round(-38 - 20 * Math.log10(Math.max(d, 1)) - 5 * counted);
    return { rssi, bars: rssi > -55 ? 4 : rssi > -65 ? 3 : rssi > -75 ? 2 : rssi > -85 ? 1 : 0, walls, walls_counted: counted, source: "sim" };
  }

  function publish() {
    const watts = BATTERY.standing_w + BATTERY.walking_w_per_mps * twin.v;
    const left = Math.max(0, BATTERY.capacity_wh - twin.usedWh);
    set("twin", {
      t: "state", seq: ++twin.seq, ts: round(twin.ts, 2),
      pose: { x: round(twin.x), y: round(twin.y), yaw: round(twin.yaw) }, v: twin.v, w: twin.w,
      mode: twin.mode, goal: twin.goal, path_id: twin.pathId, odometer_m: round(twin.odometer, 2), scale: twin.scale,
      // The minutes left are from the watts of the last minute, as the twin's: they do not jump at each turn.
      battery: { pct: round((100 * left) / BATTERY.capacity_wh, 1), watts: Math.round(watts), eta_min: Math.round((60 * left) / twin.averageW), used_wh: round(twin.usedWh, 2), source: "sim" },
      signal: signal(),
    });
  }

  // The Blocked path tags in force, as the twin takes them: open or confirmed.
  const blockedTags = () => state.incidents.filter((i) => i.type === "blocked" && (i.status === "open" || i.status === "confirmed"));
  // Does the straight line from a to b come within the keep of one of them? The mock walks straight lines only: it cannot go round.
  function blockedOn(ax, ay, bx, by) {
    const dx = bx - ax, dy = by - ay, along = dx * dx + dy * dy;
    return blockedTags().some((tag) => {
      const t = along ? Math.max(0, Math.min(1, ((tag.x - ax) * dx + (tag.y - ay) * dy) / along)) : 0;
      return Math.hypot(tag.x - (ax + t * dx), tag.y - (ay + t * dy)) < KEEP_M;
    });
  }

  function halt(reason) {
    const was = twin.goal;
    Object.assign(twin, { goal: null, pathId: null, mode: reason === "blocked" ? "blocked" : "idle", v: 0, w: 0 });
    if (reason !== "replaced") set("path", null);
    if (was || reason === "operator") emit("stopped", { t: "stopped", reason });
  }

  // 10 times a second: turn in place towards the goal, then walk straight to it.
  function tick() {
    const dt = 0.1 * twin.scale;
    twin.ts += dt;
    twin.v = twin.w = 0;
    // A Blocked path tag put on the walk under way: the mock has no other way, so it stops and says what blocked it.
    if (twin.goal && blockedOn(twin.x, twin.y, twin.goal.x, twin.goal.y) && !blockedTags().some((tag) => Math.hypot(tag.x - twin.x, tag.y - twin.y) < KEEP_M)) {
      log("twin.blocked", { x: round(twin.x), y: round(twin.y), by: "tag" });
      halt("blocked");
    }
    if (twin.goal) {
      const dx = twin.goal.x - twin.x, dy = twin.goal.y - twin.y, d = Math.hypot(dx, dy);
      const turn = d < 1e-6 ? 0 : wrap(Math.atan2(dy, dx) - twin.yaw);
      if (Math.abs(turn) > 1e-6) {
        twin.yaw = wrap(twin.yaw + Math.sign(turn) * Math.min(Math.abs(turn), ROBOT.w_max * dt));
        twin.w = Math.sign(turn) * ROBOT.w_max;
        twin.mode = "turning";
      } else {
        const step = Math.min(d, ROBOT.v_max * dt);
        twin.x += Math.cos(twin.yaw) * step;
        twin.y += Math.sin(twin.yaw) * step;
        twin.odometer += step;
        twin.v = ROBOT.v_max;
        twin.mode = "walking";
        if (d - step < 1e-6) {
          log("twin.arrived", { x: round(twin.x), y: round(twin.y) });
          halt("arrived");
        }
      }
    }
    const watts = BATTERY.standing_w + BATTERY.walking_w_per_mps * twin.v;
    twin.usedWh += (watts * dt) / 3600;
    twin.averageW += (watts - twin.averageW) * (1 - Math.exp(-dt / 60));
    publish();
  }

  // Where a click may send the robot: the place itself, the nearest allowed cell within the snap distance, or nowhere.
  function place(x, y) {
    const [c, r] = cellAt(x, y);
    if (!inside(c, r)) return { reason: "out_of_map", nearest: null };
    if (blockedTags().some((tag) => Math.hypot(tag.x - x, tag.y - y) < KEEP_M)) return { reason: "blocked", nearest: null };
    if (walkable[r * W + c] === 2) return { x, y, snapped: false };
    const near = nearest(walkable, 2, x, y, SNAP_M);
    if (near) return { x: near.x, y: near.y, snapped: true };
    const kind = cells[r * W + c];
    return { reason: kind === 2 ? "occupied" : kind === 0 ? "unknown" : "unreachable", nearest: null };
  }

  function incident(type, x, y, name) {
    const label = TYPES.find((t) => t.type === type).label;
    const used = state.incidents.filter((i) => i.type === type).length;
    return { id: "m" + ++incidentSeq, type, name: name || label + " " + (used + 1), note: "", x, y, z: 0, status: "open", outcome: "", created_at: now(), updated_at: now() };
  }

  const address = (bytes) => URL.createObjectURL(new Blob([bytes]));

  return {
    async start() {
      state.robot = ROBOT;
      set("map", { ...ROOM, negate: 0, occupied_thresh: 0.65, free_thresh: 0.196, image: null, cells: address(cells), walkable: address(walkable) });
      set("cloud", null);
      set("types", TYPES);
      set("incidents", []);
      // Made up, and it says so: in mock mode nothing was measured, so nothing may be marked "measured".
      set("wifi", { rssi: -52, noise: -90, ssid_known: true, on_robot_net: false, age_s: 3.1, source: "sim" });
      set("online", true);
      log("mission.started", { mock: true });
      publish();
      setInterval(tick, 100);
    },
    goto(x, y) {
      const id = ++gotoId;
      let to = place(x, y);
      // From inside a keep (a tag put on Cerber) it may walk straight out; else its line must stay clear of every tag.
      const inside = blockedTags().some((tag) => Math.hypot(tag.x - twin.x, tag.y - twin.y) < KEEP_M);
      if (!to.reason && !inside && blockedOn(twin.x, twin.y, to.x, to.y)) to = { reason: "blocked", nearest: null };
      if (to.reason) {
        log("twin.rejected", { x: round(x), y: round(y), reason: to.reason });
        return emit("rejected", { t: "rejected", id, reason: to.reason, nearest: to.nearest }); // a walk under way goes on
      }
      if (twin.goal) halt("replaced");
      const length = Math.hypot(to.x - twin.x, to.y - twin.y);
      Object.assign(twin, { goal: { x: round(to.x), y: round(to.y) }, pathId: id });
      set("path", { t: "path", id, points: [[round(twin.x), round(twin.y)], [round(to.x), round(to.y)]], length_m: round(length, 2), eta_s: Math.round(length / ROBOT.v_max), snapped: to.snapped, goal: twin.goal });
      log("twin.goto", { x: twin.goal.x, y: twin.goal.y, snapped: to.snapped });
    },
    stop() {
      halt("operator");
      log("twin.stopped", { reason: "operator" });
      publish(); // speed zero now, not at the next tick
    },
    teleport(x, y, yaw) {
      const to = place(x, y);
      if (to.reason) {
        log("twin.rejected", { what: "teleport", x: round(x), y: round(y), reason: to.reason });
        return emit("rejected", { t: "rejected", id: null, reason: to.reason, nearest: to.nearest });
      }
      halt("replaced");
      set("path", null);
      Object.assign(twin, { x: to.x, y: to.y, yaw: yaw || 0 });
      log("twin.teleport", { x: round(to.x), y: round(to.y), yaw: round(yaw || 0), snapped: to.snapped });
      publish();
    },
    setScale(value) {
      if ([1, 2, 4, 8].includes(value)) twin.scale = value;
    },
    // The simulated search is the server twin's (src/medbot/twin/search.py): the mock has none.
    search() { say("The mock has no search: start medbot with --map to search a room.", "warn"); },
    // The mock has a twin only: state.odom stays null, so nothing calls these.
    async placeRobot() { say("The mock has no real robot.", "warn"); return false; },
    async planWalk() { say("The mock has no real robot.", "warn"); },
    goWalk() {},
    async stopWalk() {},
    async stopAll() { this.stop(); }, // the mock has no real robot
    async forgetWalk() {},
    async placeRobotFromPhone() { say("The mock has no real robot.", "warn"); return false; },
    async setRecovery() { say("Link-loss simulation needs the medbot server.", "warn"); return null; },
    async resumeRecovery() { return null; },
    async probeRecovery() { return null; },
    async createIncident({ type, x, y, name }) {
      // Only one access point: a second one moves the first.
      const first = type === "access_point" && state.incidents.find((i) => i.type === type);
      if (first) return this.updateIncident(first.id, name ? { x, y, name } : { x, y });
      const made = incident(type, x, y, name);
      putIncident(made);
      log("incident.created", made);
      return made;
    },
    async updateIncident(id, patch) {
      const old = state.incidents.find((i) => i.id === id);
      if (!old) return say("Could not change the tag: it is gone.", "warn"), null;
      const changed = { ...old, ...patch, updated_at: now() };
      putIncident(changed);
      log("incident.updated", { id, ...patch });
      return changed;
    },
    async deleteIncident(id) {
      dropIncident(id);
      log("incident.deleted", { id });
      return true;
    },
  };
}

// --- what the page calls ------------------------------------------------------------

const backend = MOCK ? mock() : real();

// Loads everything, opens /ws/twin, fills state.
export async function start() { return backend.start(); }

// The twin. Answers come as events: `path`, `twin`, `rejected`, `stopped`.
export function goto(x, y) { return backend.goto(x, y); }
export function stop() { return backend.stop(); }
// The simulated search (docs/search.md), one mission with two starts. {} or {area: "room"}: Search this room.
// {area: "building", strategy: "gain" | "nearest", budget_s}: Explore the building. Its progress comes in state.twin.search.
export function search(opts) { backend.search(opts); }
// Lead to safety: {do: "plan" | "go" | "follows" | "back" | "on" | "end" | "cancel" | "clear", id, person}; real: the real robot's.
export async function lead(body, real = false) {
  return backend.lead ? backend.lead(body, real) : { t: "rejected", detail: "Lead to safety needs medbot: not in the mock" };
}
export function teleport(x, y, yaw) { backend.teleport(x, y, yaw); }
export function setScale(v) { backend.setScale(v); }
export async function setRecovery(opts) { return backend.setRecovery(opts); }
export async function resumeRecovery() { return backend.resumeRecovery(); }
export async function probeRecovery(vx, vy, seconds) { return backend.probeRecovery(vx, vy, seconds); }

// The real robot (medbot --robot-odom): where it stands on the map, now. Each resolves to true,
// or to false after a `say` with the server's reason. Nothing goes to the robot itself.
export async function placeRobot(x, y, heading) { return backend.placeRobot(x, y, heading); }
export async function placeRobotFromPhone() { return backend.placeRobotFromPhone(); }

// A real walk (medbot --allow-walk): plan to a point (nothing moves), then go on that plan, or stop.
export async function planWalk(x, y) { return backend.planWalk(x, y); }
export function goWalk(id) { backend.goWalk(id); }
export async function stopWalk() { return backend.stopWalk(); }
// Stop and Space: the twin, the real walk, and a stop to the real robot, all three each time.
export async function stopAll() { return backend.stopAll(); }
export async function forgetWalk() { return backend.forgetWalk(); }

// Incidents. Each resolves to the incident (deleteIncident: to true), or to
// null or false after a `say` that tells the operator why not. They do not throw.
export async function createIncident({ type, x, y, name }) { return backend.createIncident({ type, x, y, name }); }
export async function updateIncident(id, patch) { return backend.updateIncident(id, patch); }
export async function deleteIncident(id) { return backend.deleteIncident(id); }

// Only in the page: nothing goes to the server.
export function setLayer(name, on) { set("layers", { ...state.layers, [name]: !!on }); }
export function select(id) { set("selected", id ?? null); }
export function setPlacing(p) { set("placing", p ?? null); }
