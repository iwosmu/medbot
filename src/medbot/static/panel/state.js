// The panel's store: one object, and events that say which part of it changed.
// docs/panel/CONTRACTS.md §6 fixes the names. Only api.js writes to `state`;
// the menu, the scene and the robot read it and listen.
//
// After a part changed, an event with that part's name goes out:
//   map cloud twin path incidents types events wifi selected layers online odom placing walk spacePeople recovery
//   model        (with the new model_rev) the clean model beside the map was made again: the scene fetches it
// The others carry what happened, as their data:
//   floor-click {x, y}                    scene: a click on the floor, not a drag, not on a pin
//   pin-click   {id}                      scene
//   tag-drag    {type, clientX, clientY, phase: "start" | "move" | "end" | "cancel" | "hover"}   menu ("hover": a chip is armed, no drag)
//   tag-drop    {type, x, y, clientX, clientY}   scene: a chip let go over the floor
//   pin-move    {id, x, y}                scene: a pin dragged to a new place
//   rejected    the twin's "rejected" message      api
//   stopped     the twin's "stopped" message       api
//   fly-to      {x, y}                    menu: turn the camera to this place
//   say         {text, kind: "info" | "warn"}      anyone: one line for the operator
//   places placeKinds placeGroups placeEditable placeSelected placeAdding nearest    places.js
//   place-drop  {kind, x, y, clientX, clientY}   places.js: the floor was clicked for a new place; the menu asks its name
//   drill drillFrame drillRoute    drill/index.js: the fire drill, a SIMULATION (docs/drill.md); it writes state.drill, .drillFrame, .drillRoute
//   planFloor   planfloor.js: the floor from the building plan, not scanned, or null
//   areas areaKinds areasMadeFrom areaSelected    areas.js: the rooms and zones, and the one open
//   evac        evac/index.js: "Ways out", the arrows toward the nearest exit on the current floor; it writes state.evac and layers.evac

export const state = {
  map: null,          // /api/map's "map" or null
  cloud: null,        // /api/map/cloud's "cloud" or null
  twin: null,         // the last "state" message
  robot: null,        // "hello".robot
  path: null,         // the last "path" message, null after a stop or arrival
  incidents: [],      // sorted by created_at
  types: [],          // /api/incident-types
  events: [],         // the mission log, oldest first
  wifi: null,         // /api/wifi's "wifi"
  selected: null,     // an incident id
  layers: { cloud: true, ceiling: false, walkable: true, path: true, labels: true, color: true, explore: true, hiddenPeople: false, places: true },
  online: false,      // /ws/twin is open
  spacePeople: [],    // "hello".hidden_people: the space's test people the simulated search looks for, [{x, y, name}]
  recovery: null,     // /api/twin/recovery & WS "recovery" messages (simulated link-loss walk-back #11)
  odom: null,         // /api/pose's "robot": the real robot's own odometry (medbot --robot-odom), null without it. See odom.js
  placing: null,      // "The robot is here" under way: {at: null} until the first click, then {at: {x, y}}
  walk: null,         // /api/walk's "walk" (src/medbot/nav/walk.py), then /ws/walk's messages; null from a medbot without real walks
  walkNote: null,     // why the last plan or start was refused, or null; sent with the "walk" event
  // The places of the map (exits, ways in, AEDs): places.js writes these, beside api.js. docs/places.md.
  places: [], placeKinds: [], placeGroups: {}, placeEditable: false,
  placeSelected: null, // a place's id
  placeAdding: null,   // {kind} or {move: id}: the next click on the floor is that place's
  nearest: null,       // {from: {x, y, name, person}, aed, bleed, exit}: /api/places/nearest's answers
  nearestShown: null,  // the one of them whose path the scene draws: a click on its line
  // /api/map/plan-floor's "plan_floor": the floor known from the building plan but not scanned, or null. With it,
  // layers.planFloor is there too (on at the start); without it, neither. planfloor.js writes both. docs/places.md.
  planFloor: null,
  // /api/areas: the rooms and zones of the floor, read only; areas.js writes these. layers.areas ("Rooms") is there
  // only with areas. docs/places.md.
  areas: [], areaKinds: [], areasMadeFrom: "",
  areaSelected: null, // an area's id: its card is open in the menu, its outline drawn strong
  placeError: null,    // GET /api/places' "error": the places file cannot be read; medbot started with no places
};

// The panel shows the real robot, not the twin: with its odometry (--robot-odom), or when real walks are allowed.
export const isReal = () => !!(state.odom || (state.walk && state.walk.allowed));

const listeners = new Map(); // name -> Set of functions

// Returns a function that removes the listener.
export function on(name, fn) {
  if (!listeners.has(name)) listeners.set(name, new Set());
  listeners.get(name).add(fn);
  return () => listeners.get(name).delete(fn);
}

export function emit(name, data) {
  // A copy: a listener may remove itself while it runs. One that throws must
  // not keep the others from hearing it, so its error goes to the console.
  for (const fn of [...(listeners.get(name) || [])]) {
    try { fn(data); } catch (e) { console.error("panel: a listener of '" + name + "' failed", e); }
  }
}
