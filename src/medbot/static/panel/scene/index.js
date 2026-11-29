// The space: the building as a clean model, or the scan itself as a surface
// or as points; the walkable floor, the path, the pins, and Cerber walking.
// The right side of the panel.
//
// It reads `state` and listens to its events itself (docs/panel/CONTRACTS.md
// §6). main.js needs only createScene(container) and, of what it returns,
// pickFloor, setRobot and dispose.
//
//   model.js   the clean model: walls, floor, things, built here from a small JSON
//   mesh.js    the scan's surface (glb.js reads it)
//   cloud.js   the points, one draw call        floor.js   the floor's picture, the blocks
//   marks.js   the path, the goal, the footprint  pins.js    the incidents, as DOM elements
//   places.js  the places' signs (exits, AEDs), and the routes to the nearest way out and AED
//   search.js  the simulated search: viewpoints, the camera's view, error radii, the report point
//   explore.js the simulated search's map layers: Explore the building's growing map, the hidden people, the walk back's trail
//   lead.js    Lead to safety: the path to the exit, the legs, the exit, the simulated person
//   fx/        what lies over the floor on its own: the routes to the nearest (paths.js), the fire drill (drill.js), Ways out (evac.js)
//   camera.js  the camera and its moves         style.js   the scene's own CSS
//
// setEye(canvas) also draws what the simulated Cerber would see, into a small 2D canvas: the call
// card's "Simulated view" (voice/index.js). Drawn with this scene's own renderer, in the frames the
// scene draws anyway, at most 12 times a second (EYE_MS), and never while the panel shows the real robot.
//
// Cheap by design. A picture is drawn only when something changed
// (requestRender), and again each frame only while the camera or the robot
// moves. pickFloor is plane math: a line from the eye against z = 0, never
// a test against the points. The pixel ratio is 2 at most.

import { Color, DirectionalLight, Fog, Group, HemisphereLight, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from "three";
import { CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import { state, on, emit, isReal } from "../state.js";
import { createCloud } from "./cloud.js";
import { createMesh } from "./mesh.js";
import { createModel, CUT_M } from "./model.js";
import { createFloor, BLOCK_M } from "./floor.js";
import { createPlanFloor } from "./planfloor.js";
import { createAreaLabels } from "./areas.js";
import { createMarks } from "./marks.js";
import { createExploreOverlay } from "./explore.js";
import { createSearchMarks } from "./search.js";
import { createLeadMarks } from "./lead.js";
import { createPins } from "./pins.js";
import { createPlaceSigns } from "./places.js";
import { createPathFx } from "./fx/paths.js";
import { createDrillFx } from "./fx/drill.js";
import { createEvacFx } from "./fx/evac.js";
import { createRig, FOV } from "./camera.js";
import { createFloorStack } from "./floors.js";
import { createDeclutter } from "./declutter.js";
import { switchFloor } from "../floors.js";
import { STYLE } from "./style.js";
import { CLICK_PX, CLICK_MS, bytesAt, clamp, colourOf, turn } from "./util.js";
import { odomNow } from "../odom.js";

const JUMP_M = 0.75;     // a pose this far from the last one is a teleport: shown at once, not glided to
const STALE_MS = 500;    // no `twin` event for this long: the robot is not known to move any more
const SLOW_MS = 22;      // frames slower than this while the robot walks: draw the thinner cloud until it stops
const SETTLE_MS = 1500;  // after the robot stopped its model gets this long to put its feet down; then the scene rests

// Cerber's camera, for the simulated view. Not measured: the lens and the mount are the localisation
// bench's guesses (docs/localisation.md, "Not verified against the real camera"): a 1280 x 720 picture
// about 70 degrees wide (localize/camera.py, Camera.guess), about 0.38 m above the floor (tags are taped
// "at the camera's height: about 0.35 m", the mount example says 0.40), looking straight ahead.
const EYE_HEIGHT_M = 0.38;
const EYE_HFOV_DEG = 70;
const EYE_ASPECT = 16 / 9;
const EYE_FOV_DEG = (2 * Math.atan(Math.tan((EYE_HFOV_DEG * Math.PI) / 360) / EYE_ASPECT) * 180) / Math.PI; // up and down, as three counts
const EYE_MS = 1000 / 12; // the simulated view at most 12 times a second: the main view stays fast

export function createScene(container, { viewOnly = false } = {}) {
  const el = (tag, className, props = {}) => Object.assign(document.createElement(tag), { className, ...props });
  const look = el("style", "", { textContent: STYLE });
  const canvas = el("canvas", "scene-canvas");
  const labelLayer = el("div", "scene-labels");
  const note = el("p", "scene-note");
  // One plain sentence about the clean model when it is a fallback: a low scan, or no walls (the file's "note").
  // Kept for screen readers and the probe; sighted, it is the hint on the Model / Points buttons.
  const caption = el("p", "scene-caption", { hidden: true });
  const corner = el("div", "scene-corner");
  const looks = el("div", "scene-views", { hidden: true });
  looks.setAttribute("role", "group");
  looks.setAttribute("aria-label", "Look of the space");
  const views = el("div", "scene-views");
  views.setAttribute("role", "group");
  views.setAttribute("aria-label", "View");
  corner.append(looks, views);
  container.append(look, canvas, labelLayer, note, caption, corner);
  const removeDom = () => { for (const node of [look, canvas, labelLayer, note, caption, corner]) node.remove(); };

  let renderer;
  try {
    // Smoothed edges, at any pixel ratio: the clean model is thin straight lines, and those crawl without it.
    renderer = new WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "high-performance" });
  } catch (e) {
    console.error(e);
    note.textContent = "This browser cannot draw the 3D view (no WebGL).";
    return { pickFloor: () => null, setRobot() {}, dispose: removeDom };
  }
  const stageColour = colourOf("--stage", "#FAFAFA");
  renderer.setClearColor(stageColour);
  // The simulated view's sky, when the look names one (ops.css: a tone between its floor and its walls, so
  // dark walls stand against it). No token: the stage's colour, as the main view.
  const eyeSky = getComputedStyle(document.documentElement).getPropertyValue("--eye-sky").trim() ? colourOf("--eye-sky") : null;
  const labels = new CSS2DRenderer({ element: labelLayer });

  const scene = new Scene();
  // Soft light from above for the blocks and the robot's model. The cloud, the floor and the marks carry their own colours.
  // The same two lights the robot package shows its model under (robot/demo.html).
  const sun = new DirectionalLight(0xffffff, 1.5);
  sun.position.set(-0.45, 1, 0.3);
  scene.add(new HemisphereLight(0xffffff, 0xd7dbe2, 1.7), sun);

  const cloud = createCloud();
  const mesh = createMesh();
  const model = createModel();
  const floor = createFloor(renderer.capabilities.getMaxAnisotropy());
  const planFloor = createPlanFloor();
  const marks = createMarks();
  const searchMarks = createSearchMarks();
  const leadMarks = createLeadMarks();
  let frame = 0, last = 0, disposed = false;
  let eyeDirty = true; // something the simulated view shows changed since it was last drawn (setEye)
  // A picture for the main camera's moves only: the simulated view is the same after those.
  const askFrame = () => { if (!frame && !disposed) frame = requestAnimationFrame(tick); };
  const requestRender = () => { eyeDirty = true; askFrame(); };
  const exploreOverlay = createExploreOverlay(requestRender);
  const rig = createRig(canvas, { onChange: askFrame, onRest: askFrame });
  // The labels on their places, and then a look at which of them lie on one another (declutter.js).
  const declutter = createDeclutter(labels.domElement);
  const placeLabels = () => { labels.render(scene, rig.camera); declutter.ask(); };

  let width = 1, height = 1, ratio = 1;

  // --- the simulated view: the twin's eye ---------------------------------------------------
  // The same scene, from a camera where Cerber's would be. It is drawn into the corner of this
  // canvas's own picture just before the main view is drawn over it, and copied from there into the
  // card's canvas: no second renderer, nothing uploaded twice, the same colours as the main view.
  // The robot's own model is hidden for it (the camera is inside it); the pins are HTML, so not drawn.
  // Near plane 0.3 m: a wall closer than that is not cut open into a bright wedge (its light top) at the picture's edge.
  const eyeCamera = new PerspectiveCamera(EYE_FOV_DEG, EYE_ASPECT, 0.3, 120);
  let eyeTo = null, eyeAt = 0, eyeLate = 0; // eyeTo: { canvas, context, drawn } while the card shows the view
  const eyeFog = new Fog(eyeSky || stageColour, 2.5, 18);

  // Called in each picture, before the main view. Draws when the eye view is due; else asks for a later picture.
  function drawEye() {
    if (!eyeTo || !eyeDirty) return;
    const now = performance.now();
    if (now - eyeAt < EYE_MS) {
      if (!eyeLate) eyeLate = setTimeout(() => { eyeLate = 0; requestRender(); }, EYE_MS - (now - eyeAt));
      return;
    }
    eyeAt = now;
    eyeDirty = false;
    clearTimeout(eyeLate); // drawn in a picture that came anyway: the later one is not needed
    eyeLate = 0;
    const out = eyeTo.canvas, pose = !isReal() && state.twin ? shown : null;
    if (!pose) {
      eyeTo.context.clearRect(0, 0, out.width, out.height);
      eyeTo.drawn(false);
      return;
    }
    // In device pixels, at the bottom left of the drawing buffer (where the viewport starts), no larger than it.
    const w = Math.max(1, Math.min(out.width, canvas.width)), h = Math.max(1, Math.min(out.height, canvas.height));
    eyeCamera.aspect = w / h;
    eyeCamera.updateProjectionMatrix();
    eyeCamera.position.set(pose.x, EYE_HEIGHT_M, -pose.y); // three (x, y up, z) is map (x, -z)
    eyeCamera.lookAt(pose.x + Math.cos(pose.yaw), EYE_HEIGHT_M, -pose.y - Math.sin(pose.yaw));
    const hidden = robot && robot.object.visible;
    if (hidden) robot.object.visible = false;
    // A camera sees the floor, not the map drawn on it: the exploration's cells, the path and its goal, the
    // search's rings and fan, the lead's marks, the rooms' outlines and the path's effects are left out.
    const flatMarks = [exploreOverlay.object, marks.object, searchMarks.object, leadMarks.object, areas.object, ...fx.map((f) => f.object)];
    const wasShown = flatMarks.map((o) => o.visible);
    for (const o of flatMarks) o.visible = false;
    // Fog the colour of the sky: far walls fade into it, so the floor, the near walls and the horizon read apart.
    scene.fog = eyeFog;
    if (eyeSky) renderer.setClearColor(eyeSky);
    cloud.resize(h, EYE_FOV_DEG, ratio);
    renderer.setViewport(0, 0, w / ratio, h / ratio);
    renderer.render(scene, eyeCamera);
    if (eyeSky) renderer.setClearColor(stageColour);
    scene.fog = null;
    flatMarks.forEach((o, i) => { o.visible = wasShown[i]; });
    // Read in the same task as the drawing: the buffer is still whole (no preserveDrawingBuffer needed).
    eyeTo.context.drawImage(canvas, 0, canvas.height - h, w, h, 0, 0, out.width, out.height);
    renderer.setViewport(0, 0, width, height);
    cloud.resize(height * ratio, FOV, ratio);
    if (hidden) robot.object.visible = true;
    eyeTo.drawn(true);
  }

  // Where on the floor (the plane z = 0) a point of the screen is. A line
  // from the eye through that point, cut with the plane. null outside the
  // scene, at or above the horizon, and farther than the camera draws.
  const eye = new Vector3(), ray = new Vector3();
  function pickFloor(clientX, clientY) {
    const box = container.getBoundingClientRect();
    if (clientX < box.left || clientX > box.right || clientY < box.top || clientY > box.bottom) return null;
    const camera = rig.camera;
    camera.updateMatrixWorld();
    eye.setFromMatrixPosition(camera.matrixWorld);
    ray.set(((clientX - box.left) / box.width) * 2 - 1, 1 - ((clientY - box.top) / box.height) * 2, 0.5).unproject(camera).sub(eye);
    if (ray.y > -1e-9) return null;
    const k = -eye.y / ray.y;
    if (k * Math.hypot(ray.x, ray.z) > camera.far) return null;
    return { x: eye.x + k * ray.x, y: -(eye.z + k * ray.z) }; // three (x, 0, z) is map (x, -z)
  }

  const pins = createPins({ pickFloor, placeLabels });
  const places = createPlaceSigns({ placeLabels, requestRender, drawRoutes: false }); // exits, ways in, AEDs; their routes are fx's
  const areas = createAreaLabels({ placeLabels, requestRender }); // the rooms: outlines on the floor, names
  // What moves on its own (scene/fx/): the routes to the nearest, alive; the fire drill (a simulation). Each update() says when it wants its next
  // picture (0 at once, ms, or -1 at rest), so the scene still rests when nothing moves.
  // "Ways out" first: its flow lies under the routes on the floor (fx/evac.js; it asks for a picture while it flows).
  const fx = [createEvacFx({ requestRender }), createPathFx({ placeLabels, requestRender })];
  if (state.drill) fx.push(createDrillFx({ placeLabels, requestRender, container, model }));
  let fxWait = -1, fxTimer = 0;
  // `here`: the current floor, all of it. At rest it is the scene's frame; in the Stack view and a floor switch it rides its plate (floors.js).
  const here = new Group();
  scene.add(here);
  here.add(floor.object, planFloor.object, exploreOverlay.object, cloud.object, mesh.object, model.object, marks.object, searchMarks.object, leadMarks.object, pins.object, places.object, areas.object, ...fx.map((f) => f.object));

  // --- the three buttons ----------------------------------------------------------
  const buttons = {};
  for (const [name, text, title] of [["3d", "3D", "Three-quarter view"], ["top", "Top", "From above, north up"], ["fit", "Fit", "The whole map"]]) {
    buttons[name] = el("button", "", { type: "button", textContent: text, title, onclick: () => rig.view(name) });
    views.append(buttons[name]);
  }
  // The building's other floors: the floor switch, the Stack button, the ghost plates (floors.js). Nothing without a floors file.
  const stack = createFloorStack({
    container, views, here, rig, requestRender,
    contentReady: () => floor.ready,
    contentBox: () => union(floor.bounds(), planFloor.bounds()),
    onSettle: (home) => { if (home) { refit(); rig.view("home"); } },
  });
  scene.add(stack.object);
  fx.push(stack);
  let shownTop = null;
  function markView() {
    const top = rig.top;
    if (top === shownTop) return;
    shownTop = top;
    buttons["3d"].setAttribute("aria-pressed", String(!top));
    buttons.top.setAttribute("aria-pressed", String(top));
  }

  // --- the look of the space: the clean model, the scan's surface, the scan's points ---------
  // A map with a clean model (model.js) is shown as that. The scan itself stays one click away, as a surface
  // (mesh.js) and as points: a button for each look the map has, and none when it has one look only.
  // A view choice, as 3D and Top are: not in `state`. Should the menu get a switch for it, it is
  // `state.layers.solid`: when that is set it decides (true: the best solid look, false: the points) and the
  // buttons are gone.
  const LOOKS = [["clean", "Model", "The building as a clean model"], ["solid", "Scan", "The scan as a surface"], ["points", "Points", "The scan's points"]];
  let lookWanted = null, shownLooks = null; // lookWanted: what the operator chose; null: the best the map has
  for (const [name, text, title] of LOOKS) {
    buttons[name] = el("button", "", { type: "button", textContent: text, title, hidden: true, onclick: () => { lookWanted = name; wantMesh(); requestRender(); } });
    looks.append(buttons[name]);
  }
  // Which looks the map has. The scan's surface counts when its facts are known: its bytes come when it is first shown.
  const has = () => ({ clean: model.loaded, solid: !!meshFacts, points: cloud.loaded });
  // The look to draw now: "clean", "solid", "points", or "" for none of them (the layer is off, or nothing has come yet).
  function lookNow() {
    if (!state.layers.cloud) return "";
    const there = has(), switched = typeof state.layers.solid === "boolean";
    if (switched && !state.layers.solid) return there.points ? "points" : "";
    const want = switched ? null : lookWanted;
    if (want && there[want]) return want === "solid" && !mesh.loaded ? (there.points ? "points" : "") : want;
    if (there.clean) return "clean";
    if (mesh.loaded) return "solid";
    return there.points ? "points" : "";
  }
  function markLook(look) {
    const there = has(), offer = state.layers.cloud && typeof state.layers.solid !== "boolean" && Object.values(there).filter(Boolean).length > 1;
    const pressed = lookWanted === "solid" && there.solid && !mesh.loaded ? "solid" : look; // chosen, and still on its way
    const key = offer ? LOOKS.map(([name]) => (there[name] ? name : "")).join() + ":" + pressed : "";
    if (key === shownLooks) return;
    shownLooks = key;
    looks.hidden = !offer;
    for (const [name] of LOOKS) {
      buttons[name].hidden = !there[name];
      buttons[name].setAttribute("aria-pressed", String(offer && name === pressed));
    }
    // With no clean model the scan's surface is the map's model, and is called so, as it was before there was a clean one.
    buttons.solid.textContent = there.clean ? "Scan" : "Model";
    buttons.solid.title = there.clean ? "The scan as a surface" : "The space as solid surfaces";
  }

  // --- the map, the mask, the cloud, the model ------------------------------------
  let cloudLoading = false, modelLoading = false, walkableRev, walkableAsk = 0, meshAsk = 0, modelAsk = 0;
  let meshFacts = null, meshBytes = null; // the scan's surface: what /api/map/mesh said, and the fetch of its file once begun
  let modelNote = "";                     // the clean model's "note": why it is a fallback, or "" for a model read as asked

  // What Fit shows: the seen part of the map, else the map, else the cloud; as high as what stands on it.
  // The models stand where the cloud does, so they change nothing here but the height.
  // Two boxes [x0, y0, x1, y1] as one; either may be null.
  const union = (a, b) => (a && b ? [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])] : a || b);
  function refit() {
    if (stack.on && stack.box()) return rig.setBox(stack.box(union(floor.bounds(), planFloor.bounds()))); // the Stack view: every floor in the picture
    const m = state.map, c = cloud.loaded ? state.cloud : null;
    const b = union(floor.bounds(), planFloor.bounds())
      || (m && [m.origin[0], m.origin[1], m.origin[0] + m.width * m.resolution, m.origin[1] + m.height * m.resolution])
      || (c && [c.min[0], c.min[1], c.max[0], c.max[1]]);
    if (!b) return;
    rig.setBox({ x0: b[0], y0: b[1], x1: b[2], y1: b[3], top: c ? Math.min(c.max[2], c.ceiling_z ?? c.max[2]) : model.loaded ? CUT_M : BLOCK_M, startView: m?.startView });
  }

  async function loadMap() {
    const m = state.map;
    if (!stack.holdsCamera()) rig.reset(); // a floor switch: the camera follows the floors, it does not start again
    lookWanted = null;
    floor.setMap(null);
    searchMarks.setMap(null);
    note.textContent = m ? "" : (state.scanMessage || "No map. Start medbot with --map, or open /panel?mock=1.");
    refit();
    requestRender();
    if (!m) return;
    let cells;
    try {
      cells = new Uint8Array(await bytesAt(m.cells, m.signal));
      if (cells.length !== m.width * m.height) throw new Error("the cells do not fit the map");
    } catch (e) {
      if (state.map !== m || disposed || m.signal?.aborted) return;
      note.textContent = "The map's cells did not load.";
      return console.error(e);
    }
    if (state.map !== m || disposed) return; // another map came meanwhile
    floor.setMap(m, cells);
    searchMarks.setMap(m, cells);
    floor.setTint(state.layers.walkable);
    refit();
    requestRender();
    loadWalkable();
  }

  // The twin's mask. Asked again when the twin says its area changed (`walkable_rev`, after a teleport).
  async function loadWalkable() {
    const m = state.map, ask = ++walkableAsk;
    if (!m || !m.walkable || !floor.ready) {
      if (floor.ready) { floor.setWalkable(null); requestRender(); }
      return;
    }
    let mask;
    try {
      mask = new Uint8Array(await bytesAt(m.walkable));
    } catch {
      return; // no mask (the twin is not there): the floor has no tint, nothing else is lost
    }
    if (state.map !== m || ask !== walkableAsk || disposed || mask.length !== m.width * m.height) return;
    floor.setWalkable(mask);
    requestRender();
  }

  async function loadCloud() {
    const facts = state.cloud;
    cloud.clear();
    cloudLoading = !!facts;
    requestRender();
    if (!facts) return;
    try {
      const buffer = await bytesAt(facts.points, facts.signal);
      if (state.cloud !== facts || disposed) return;
      cloud.load(facts, buffer);
    } catch (e) {
      if (state.cloud !== facts || disposed || facts.signal?.aborted) return;
      console.error(e);
      emit("say", { text: "The point cloud did not load: " + e.message + ". The walls are shown as blocks.", kind: "warn" });
    }
    cloudLoading = false;
    refit();
    requestRender();
  }

  // The scan's surface beside the map, when there is one. The scene asks for it itself: it is the scene's own
  // file, as the floor's cells are. A map made in the page (mock mode, perf.html) has none to ask for.
  // Its facts first. Its bytes (tens of megabytes) at once when it is the map's best look, as before; with a
  // clean model they wait until the operator asks for the Scan look.
  async function loadMesh() {
    const m = state.map, ask = ++meshAsk;
    mesh.clear();
    meshFacts = meshBytes = null;
    requestRender();
    if (!m || typeof m.cells !== "string" || !m.cells.startsWith("/")) return;
    try {
      let facts = m.scanAssets?.mesh;
      if (!m.scanAssets) {
        const r = await fetch("/api/map/mesh");
        if (!r.ok) return;
        facts = (await r.json()).mesh;
      }
      if (!facts || ask !== meshAsk || disposed) return;
      meshFacts = facts;
    } catch (e) {
      if (ask === meshAsk) console.error(e);
      return;
    }
    wantMesh();
    requestRender();
  }

  // Fetch the surface's file when it is to be shown: no clean model stands in for it, or the operator chose it.
  function wantMesh() {
    if (!meshFacts || meshBytes || mesh.loaded) return;
    if (modelLoading || (model.loaded && lookWanted !== "solid")) return;
    const facts = meshFacts, ask = meshAsk;
    meshBytes = bytesAt(facts.mesh, state.map?.signal).then((buffer) => {
      if (ask !== meshAsk || disposed) return;
      mesh.load(facts, buffer, requestRender);
    }).catch((e) => {
      if (ask !== meshAsk) return;
      console.error(e);
      meshFacts = null; // no button for a look that cannot be shown
      if (lookWanted === "solid") lookWanted = null;
      emit("say", { text: "The solid model did not load: " + e.message + ". " + (model.loaded ? "The clean model is shown." : "The point cloud is shown."), kind: "warn" });
    }).finally(requestRender);
  }

  // The clean model beside the map, when there is one: a few kilobytes, built here. Asked for as the surface is.
  async function loadModel() {
    const m = state.map, ask = ++modelAsk;
    model.clear();
    modelNote = "";
    modelLoading = !!(m && typeof m.cells === "string" && m.cells.startsWith("/"));
    requestRender();
    if (!modelLoading) return;
    try {
      let facts = m.scanAssets?.model;
      if (!m.scanAssets) {
        const r = await fetch("/api/map/model");
        facts = r.ok ? (await r.json()).model : null;
      }
      if (ask !== modelAsk || disposed) return;
      if (facts) model.load(facts);
      if (facts && typeof facts.note === "string") modelNote = facts.note;
    } catch (e) {
      if (ask !== modelAsk) return;
      console.error(e);
      emit("say", { text: "The clean model did not load: " + e.message + ". The scan is shown.", kind: "warn" });
    }
    modelLoading = false;
    wantMesh();
    refit();
    requestRender();
  }

  // --- the robot ---------------------------------------------------------------------
  // The twin's poses come 10 times a second. Each one is glided to from the
  // pose drawn now, over the time the last two were apart: the robot moves
  // every frame, one message behind, and never jumps.
  //
  // With the real robot's odometry (state.odom, medbot --robot-odom) the model
  // is the real robot: it stands at the odometry's place on the map, glided to
  // the same way, and the twin's poses are not shown. Not on the map: no model.
  // No fresh odometry: a grey, see-through model at the last place. While the
  // operator places it ("The robot is here"), a light model stands at the click
  // and turns toward the pointer.
  let robot = null;
  let shown = null, from = null, to = null, glideStart = 0, glideSpan = 100;
  let lastTwin = 0, lastV = 0, lastW = 0;
  let lastWalk = 0; // the last frame in which the robot moved over the floor
  let real = false, realLook = ""; // the model shows the real robot; how it was drawn last
  let hover = null; // the floor under the mouse while the operator places the robot

  function onTwin(t) {
    if (!t?.pose) {
      shown = from = to = null;
      walkableRev = undefined;
      lastV = lastW = 0;
      marks.setRobot(null);
      if (robot) robot.object.visible = false;
      requestRender();
      return;
    }
    if (t.walkable_rev !== walkableRev) {
      walkableRev = t.walkable_rev;
      loadWalkable();
    }
    if (isReal()) return; // the model is the real robot's
    aimAt(t.pose);
    if (same && (t.v !== lastV || t.w !== lastW)) requestRender(); // it starts or stops on the spot: the model's gait changes
    lastV = t.v;
    lastW = t.w;
    // A twin that stands still sends the same pose 10 times a second: no picture is drawn for those.
  }

  // Real walks without the odometry: the model stands where the phone on the robot says.
  // The walk's plan is the path drawn: once for each plan, not for each message.
  let walkPathKey = "";
  function onWalk(w) {
    const plan = w && (w.state === "planned" || w.state === "walking") ? w.plan : null;
    const key = plan ? plan.id + ":" + w.state : "";
    if (key !== walkPathKey) {
      walkPathKey = key;
      realPath = plan ? { points: plan.path, goal: plan.goal, length_m: plan.length_m } : null;
      showPath();
    }
    if (state.odom || !w || !w.allowed) return;
    if (!real) { real = true; shown = from = to = null; }
    const look = w.pose ? "live" : "none";
    if (look !== realLook) { realLook = look; requestRender(); }
    if (!w.pose) { shown = from = to = null; return; }
    aimAt({ x: w.pose.x, y: w.pose.y, yaw: w.pose.heading });
  }
  let realPath = null;

  function onOdom(o) {
    if (!o) return;
    if (!real) { real = true; shown = from = to = null; } // from the twin's place to the real one: no glide between them
    const look = odomNow(o, performance.now()).look;
    if (look !== realLook) { realLook = look; requestRender(); }
    if (!o.pose) { shown = from = to = null; return; }
    aimAt({ x: o.pose.x, y: o.pose.y, yaw: o.pose.heading });
  }

  // A new pose to show: at once after a jump, else glided to. Sets `same` when nothing changed.
  let same = false;
  function aimAt(p) {
    const now = performance.now();
    const gap = lastTwin ? now - lastTwin : 100;
    lastTwin = now;
    const aim = to || shown;
    same = !!aim && aim.x === p.x && aim.y === p.y && aim.yaw === p.yaw;
    if (!shown || Math.hypot(p.x - shown.x, p.y - shown.y) > JUMP_M) {
      shown = { x: p.x, y: p.y, yaw: p.yaw };
      from = to = null;
      same = false;
      requestRender();
    } else if (!same) {
      from = { ...shown };
      to = { x: p.x, y: p.y, yaw: p.yaw };
      glideStart = now;
      glideSpan = clamp(gap, 50, 250);
      requestRender();
    }
  }

  // Where the light model stands while the operator places the robot, or null.
  function ghostPose() {
    const p = state.placing;
    if (!p || !p.at) return null;
    const far = hover && Math.hypot(hover.x - p.at.x, hover.y - p.at.y) > 0.05;
    return { x: p.at.x, y: p.at.y, yaw: far ? Math.atan2(hover.y - p.at.y, hover.x - p.at.x) : 0 };
  }

  // How the model's materials look: "live" as built, "stale" grey and see-through, "ghost" light and see-through.
  const GREY = new Color(0x9a9aa0);
  let lookShown = "live", materials = [];
  function setLook(look) {
    if (look === lookShown || !robot) return;
    lookShown = look;
    for (const m of materials) {
      const was = m.userData.was;
      if (look === "live") Object.assign(m, { transparent: was.transparent, opacity: was.opacity, depthWrite: was.depthWrite });
      else Object.assign(m, { transparent: true, opacity: look === "ghost" ? 0.45 : 0.35, depthWrite: false });
      if (m.color) m.color.copy(was.color).lerp(GREY, look === "stale" ? 0.75 : 0);
      m.needsUpdate = true;
    }
  }
  function keepMaterials(object) {
    const found = new Set();
    object.traverse((part) => { for (const m of [].concat(part.material || [])) found.add(m); });
    materials = [...found];
    for (const m of materials) m.userData.was = { transparent: m.transparent, opacity: m.opacity, depthWrite: m.depthWrite, color: m.color ? m.color.clone() : null };
    lookShown = "live";
  }

  // Each frame. True while the robot still moves.
  function moveRobot(now, dt) {
    const t = state.twin, odom = state.odom, ghost = ghostPose(), realNow = isReal();
    const realPose = odom ? odom.pose : state.walk ? state.walk.pose : null;
    // No pose yet (the twin has not spoken, the real robot is not on the map): no robot, not one at the map's origin.
    const there = !!ghost || (realNow ? !!(realPose && shown) : !!(t && shown));
    if (robot) robot.object.visible = there;
    if (!there) {
      marks.setRobot(null);
      leadMarks.setRobot(null);
      return false;
    }
    let gliding = false;
    if (to) {
      const k = clamp((now - glideStart) / glideSpan, 0, 1);
      shown = { x: from.x + (to.x - from.x) * k, y: from.y + (to.y - from.y) * k, yaw: turn(from.yaw, to.yaw, k) };
      if (k >= 1) to = null;
      else gliding = true;
    }
    // The real robot's speed is not told: the model walks while its pose moves (robot/index.js, CREEP).
    const fresh = !realNow && now - lastTwin < STALE_MS;
    const walking = !ghost && (gliding || (fresh && (t.v !== 0 || t.w !== 0)));
    if (walking) lastWalk = now;
    const pose = ghost || shown;
    setLook(ghost ? "ghost" : odom && odomNow(odom, performance.now()).look !== "live" ? "stale" : "live");
    marks.setRobot(pose, state.robot ? state.robot.radius : 0.4);
    searchMarks.setRobot(realNow || ghost ? null : pose);
    leadMarks.setRobot(ghost ? null : pose); // the lead's line starts where Cerber stands
    let alive = false;
    if (robot) {
      robot.setPose(pose.x, pose.y, pose.yaw);
      robot.setMotion(fresh ? t.v : 0, fresh ? t.w : 0);
      alive = !!robot.update(dt);
    }
    // A model that breathes says "something still moves" for ever. A standing robot is no reason to draw
    // the whole cloud 60 times a second: after the walk it gets the time to settle, then the scene rests.
    return walking || (alive && now - lastWalk < SETTLE_MS);
  }

  // --- drawing -------------------------------------------------------------------------
  const counts = { frames: 0, drawMs: 0, fxMs: 0 };   // for scene/perf.html
  let slow = false, streak = 0, pace = 0;    // pace: the smoothed time between frames while the robot walks

  function draw() {
    // One look of the space at a time: the clean model when the map has one, else the scan's surface, else its points.
    // Nothing of the scan while the clean model is still asked for: the points would flash before it.
    const look = modelLoading ? "" : lookNow(), solid = look === "solid", clean = look === "clean";
    const measuredFloor = look === "points" && !!state.map?.scanAssets;
    // The clean model's walls are cut low, as a doll's house; the Ceiling layer gives them their full height.
    model.show({ on: clean, full: state.layers.ceiling });
    mesh.show({ on: solid, ceiling: state.layers.ceiling, colour: state.layers.color, flatFloor: floor.ready });
    // Both models have a floor of their own. The floor's picture is then only the green of the walkable area over it.
    floor.setGlass(solid || clean || measuredFloor);
    markLook(look);
    const said = clean ? modelNote : "";
    // Said as the hint of the look's buttons, not as a paragraph over the map: it is a fact about the file, not about now.
    if (caption.textContent !== said) { caption.textContent = said; looks.title = said; }
    cloud.show({ on: look === "points", thin: rig.moving || slow, ceiling: state.layers.ceiling, colour: state.layers.color, floorCut: floor.ready && !measuredFloor });
    // The blocks stand in for the cloud: when there is none, or its layer is off. Not while it loads: they would flash.
    floor.showBlocks(!(state.layers.cloud && (look || cloudLoading || modelLoading)));
    marks.update(rig.camera, height * ratio, ratio);
    leadMarks.update(rig.camera, height * ratio, ratio);
    searchMarks.update(rig.camera); // the find's halo keeps its size on the screen (search.js)
    places.update(rig.camera, height * ratio, ratio);
    areas.update(rig.camera, width, height);
    fxWait = -1;
    const fxBegan = performance.now();
    for (const f of fx) { const w = f.update(rig.camera, height * ratio, ratio, performance.now()); if (w >= 0) fxWait = fxWait < 0 ? w : Math.min(fxWait, w); }
    counts.fxMs = performance.now() - fxBegan;
    markView();
    drawEye(); // first: the main view is drawn over the corner it used
    const began = performance.now();
    renderer.render(scene, rig.camera);
    placeLabels();
    counts.frames++;
    counts.drawMs = performance.now() - began;
  }

  function tick(now) {
    frame = 0;
    clearTimeout(fxTimer);
    const gap = last ? now - last : 0;
    last = now;
    const cameraMoves = rig.update(now);
    const robotMoves = moveRobot(now, Math.min(0.1, gap / 1000));
    // The robot walks and the camera rests: every frame draws the whole cloud. On a machine where that is too much, the thinner one.
    if (robotMoves && !rig.moving && gap) {
      pace = streak++ ? pace + 0.15 * (gap - pace) : gap;
      if (streak > 20 && pace > SLOW_MS) slow = true;
    } else if (!robotMoves) {
      if (slow) requestRender(); // it stopped: once more, with all the points
      slow = false;
      streak = 0;
    }
    draw();
    if (robotMoves || fxWait === 0) requestRender();
    else if (cameraMoves) askFrame();
    else {
      if (!frame) last = 0; // nothing moves: the next picture starts a new count of time
      if (fxWait > 0 && !document.hidden) fxTimer = setTimeout(requestRender, fxWait); // a flow at its own pace
    }
  }

  function resize() {
    const box = container.getBoundingClientRect();
    width = Math.max(1, Math.round(box.width));
    height = Math.max(1, Math.round(box.height));
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(ratio);
    renderer.setSize(width, height, false); // the canvas fills the container through CSS
    labels.setSize(width, height);
    rig.resize(width, height);
    cloud.resize(height * ratio, FOV, ratio);
    draw(); // at once: a new size clears the canvas
  }

  // --- the pointer on the floor -----------------------------------------------------------
  // A press and release within 5 px and 400 ms is a click on the floor. Anything else is the camera's.
  let press = null;
  const onDown = (e) => {
    press = e.isPrimary && e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey ? { x: e.clientX, y: e.clientY, at: e.timeStamp } : null;
  };
  const onUp = (e) => {
    const p = press;
    press = null;
    if (!p || Math.hypot(e.clientX - p.x, e.clientY - p.y) > CLICK_PX || e.timeStamp - p.at > CLICK_MS) return;
    const plate = stack.pick(e.clientX, e.clientY, rig.camera); // the Stack view: a click on another floor's plate shows that floor
    if (plate) return void switchFloor(plate);
    const at = pickFloor(e.clientX, e.clientY);
    if (at) emit("floor-click", at);
  };
  const onCancel = () => { press = null; };
  // A drag that starts on a sign, a room's name or a pin that is not selected is the camera's, as on the floor
  // beside it: only the selected pin moves with the pointer (pins.js). Once the pointer has gone farther than a
  // click, the press is given to the canvas, where the camera's controls listen; the release is theirs too.
  const onLabelDown = (down) => {
    if (!down.isPrimary || (down.button !== 0 && down.button !== 2)) return;
    const el = down.target.closest ? down.target.closest(".pin, .place, .area-label") : null;
    if (!el || (el.classList.contains("pin") && (el.classList.contains("is-selected") || el.classList.contains("pin--ghost")))) return;
    const done = () => {
      window.removeEventListener("pointermove", move, true);
      window.removeEventListener("pointerup", done, true);
      window.removeEventListener("pointercancel", done, true);
    };
    const move = (e) => {
      if (e.pointerId !== down.pointerId || Math.hypot(e.clientX - down.clientX, e.clientY - down.clientY) <= CLICK_PX) return;
      done();
      canvas.dispatchEvent(new PointerEvent("pointerdown", {
        bubbles: true, cancelable: true, pointerId: down.pointerId, pointerType: down.pointerType, isPrimary: true,
        button: down.button, buttons: down.buttons || 1, clientX: down.clientX, clientY: down.clientY,
        ctrlKey: down.ctrlKey, metaKey: down.metaKey, shiftKey: down.shiftKey, altKey: down.altKey,
      }));
      // Not a click on what the drag began on, wherever the browser sends it.
      const eat = (click) => { click.stopPropagation(); click.preventDefault(); };
      const up = () => {
        window.removeEventListener("pointerup", up, true);
        window.addEventListener("click", eat, true);
        setTimeout(() => window.removeEventListener("click", eat, true), 0);
      };
      window.addEventListener("pointerup", up, true);
    };
    window.addEventListener("pointermove", move, true);
    window.addEventListener("pointerup", done, true);
    window.addEventListener("pointercancel", done, true);
  };
  // The pointer's look says where a click sends the robot: a hand over its area, an arrow elsewhere.
  const onMove = (e) => {
    if (e.pointerType !== "mouse") return;
    const at = e.buttons ? null : pickFloor(e.clientX, e.clientY);
    if (state.placing) {
      canvas.style.cursor = e.buttons ? "grabbing" : "crosshair";
      if (at && state.placing.at) { hover = at; requestRender(); } // the light model turns toward the pointer
      return;
    }
    // With the real robot a click walks nothing: no hand.
    const walks = isReal() ? !!(state.walk && state.walk.allowed) : true; // a click plans a real walk, or walks the twin
    if (!e.buttons && stack.pick(e.clientX, e.clientY, rig.camera)) { canvas.style.cursor = "pointer"; return; }
    canvas.style.cursor = e.buttons ? "grabbing" : walks && at && floor.walkableAt(at.x, at.y) === 2 ? "pointer" : "default";
  };
  // The wheel over a pin or its name is the camera's too: the pins lie over the canvas, and on a map
  // with many tags the zoom would stop wherever the pointer met one.
  const onPinWheel = (e) => {
    e.preventDefault();
    canvas.dispatchEvent(new WheelEvent("wheel", e));
  };
  if (!viewOnly) {
    canvas.addEventListener("pointerdown", onDown);
    canvas.addEventListener("pointerup", onUp);
    canvas.addEventListener("pointercancel", onCancel);
    canvas.addEventListener("pointermove", onMove);
  }
  canvas.addEventListener("webglcontextrestored", requestRender);
  // A hidden tab draws nothing: the flow's timer stops, and the first picture after it is drawn when the tab shows again.
  const onVisible = () => { if (document.hidden) clearTimeout(fxTimer); else requestRender(); };
  document.addEventListener("visibilitychange", onVisible);
  labelLayer.addEventListener("wheel", onPinWheel, { passive: false });
  labelLayer.addEventListener("pointerdown", onLabelDown);

  // --- what the scene listens to -------------------------------------------------------------
  // With the real robot the path is the real walk's plan; the twin's is not shown.
  // The simulated search's marks: the twin's report, and the radius of each incident that has one.
  let searchShown = null;
  function showSearch() {
    const s = state.twin ? state.twin.search : null, key = [s, state.incidents, isReal()];
    if (searchShown && key.every((v, i) => v === searchShown[i])) return;
    searchShown = key;
    searchMarks.setSearch(s, isReal());
    searchMarks.setIncidents(state.incidents);
    searchLayers(); // the exploration's map, asked again when its rev changes; the found person turns green
    requestRender();
  }
  // Lead to safety: the real robot's lead when the panel shows it, else the twin's.
  let leadShown = null;
  function showLead() {
    const r = isReal() ? (state.walk ? state.walk.lead : null) : (state.twin ? state.twin.lead : null);
    const key = JSON.stringify(r && r.state !== "idle" ? [r.state, r.path, r.exit, r.person] : null);
    if (key === leadShown) return;
    leadShown = key;
    leadMarks.setLead(r);
    showPath();
  }
  // During a lead its own line is the route: the walk's path to each leg's end would lie beside it (lead.js).
  const showPath = () => {
    const r = isReal() ? (state.walk ? state.walk.lead : null) : (state.twin ? state.twin.lead : null);
    marks.setPath(leadMarks.leadLive(r) ? null : isReal() ? realPath : state.path, state.layers.path);
    requestRender();
  };
  const searchLayers = () => exploreOverlay.setSearch(state.twin ? state.twin.search : null, state.spacePeople,
    { visible: state.layers.explore !== false, showHiddenPeople: !!state.layers.hiddenPeople, real: isReal() });
  const showSimOverlays = () => {
    searchLayers();
    exploreOverlay.setRecovery(state.recovery, { real: isReal() });
    requestRender();
  };
  const off = [
    on("map", loadMap),
    on("planFloor", (f) => { planFloor.set(f).then(() => { refit(); requestRender(); }); }),
    on("map", loadMesh),
    on("map", loadModel),
    on("map", showSimOverlays),
    on("model", loadModel),   // the model was made after the map (a scan from the phone): fetched again
    on("walkable", loadWalkable),
    on("cloud", loadCloud),
    on("twin", onTwin),
    on("spacePeople", showSimOverlays),
    on("recovery", showSimOverlays),
    on("odom", onOdom),
    on("odom", showSimOverlays),
    on("walk", onWalk),
    on("walk", showSimOverlays),
    on("placing", () => { hover = null; canvas.style.cursor = state.placing ? "crosshair" : "default"; requestRender(); }),
    on("online", requestRender),
    on("path", showPath),
    on("layers", () => {
      floor.setTint(state.layers.walkable);
      const was = planFloor.bounds();
      planFloor.setOn(state.layers.planFloor !== false);
      if (!was !== !planFloor.bounds()) refit();
      showSimOverlays();
      requestRender();
      showPath(); // the cloud's layers are read at each picture; the labels layer is the menu's and panel.css's
    }),
    on("fly-to", ({ x, y }) => rig.flyTo(x, y)),
    on("twin", showSearch),
    on("incidents", showSearch),
    on("walk", showSearch),
    on("odom", showSearch),
    on("twin", showLead),
    on("walk", showLead),
  ];
  const watch = new ResizeObserver(resize);
  watch.observe(container);
  resize();
  if (state.map) loadMap();
  if (state.map) loadMesh();
  if (state.map) loadModel();
  if (state.cloud) loadCloud();
  if (state.twin) onTwin(state.twin);
  if (state.odom) onOdom(state.odom);
  showSimOverlays();
  showPath();
  showSearch();

  return {
    pickFloor,
    adjustView: (yaw, pitch, scale) => rig.adjust(yaw, pitch, scale),
    homeView: () => rig.view("home"),

    // What createRobot() returns. The scene owns its motion: setPose, setMotion and update(dt), each frame while it moves.
    setRobot(next) {
      if (robot) here.remove(robot.object);
      robot = next;
      if (robot) {
        keepMaterials(robot.object);
        robot.object.visible = !!(state.twin && shown);
        here.add(robot.object);
      }
      lastWalk = performance.now(); // a new model may settle too
      requestRender();
    },

    // The card's canvas to draw the simulated view into, or null to stop. drawn(true | false) is told after
    // each of its pictures whether there was a simulated robot to see from.
    setEye(target, drawn = () => {}) {
      eyeTo = target ? { canvas: target, context: target.getContext("2d"), drawn } : null;
      clearTimeout(eyeLate);
      eyeLate = 0;
      eyeAt = 0;
      eyeDirty = true;
      if (eyeTo) requestRender();
    },

    dispose() {
      disposed = true;
      eyeTo = null;
      clearTimeout(eyeLate);
      cancelAnimationFrame(frame);
      clearTimeout(fxTimer);
      document.removeEventListener("visibilitychange", onVisible);
      fx.forEach((f) => f.dispose());
      off.forEach((stop) => stop());
      watch.disconnect();
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointerup", onUp);
      canvas.removeEventListener("pointercancel", onCancel);
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("webglcontextrestored", requestRender);
      labelLayer.removeEventListener("wheel", onPinWheel);
      labelLayer.removeEventListener("pointerdown", onLabelDown);
      if (robot) scene.remove(robot.object); // the robot's own to dispose of
      pins.dispose();
      places.dispose();
      areas.dispose();
      rig.dispose();
      exploreOverlay.dispose();
      declutter.dispose();
      cloud.dispose();
      mesh.dispose();
      model.dispose();
      floor.dispose();
      planFloor.dispose();
      marks.dispose();
      searchMarks.dispose();
      leadMarks.dispose();
      renderer.dispose();
      removeDom();
    },

    // Not part of the contract: scene/perf.html and browser checks look inside through this.
    probe: {
      renderer,
      camera: rig.camera,
      orbit: (angle) => rig.orbit(angle),       // turns the camera as a drag would
      view: (name) => rig.view(name),
      look: (v) => { rig.look(v); draw(); },    // the camera at a view, at once
      draw,                                     // one picture, now
      setLook: (name) => { lookWanted = name; wantMesh(); draw(); },      // "clean", "solid" or "points", as the buttons
      looks: () => ({ ...has(), now: lookNow() }),
      caption: () => caption.textContent,  // the sentence under a fallback model, or ""
      fx: () => fx.map((f) => (f.probe ? f.probe() : null)),
      stats: () => ({ frames: counts.frames, drawMs: counts.drawMs, fxMs: counts.fxMs, points: cloud.drawn, triangles: mesh.drawn, clean: model.drawn, calls: renderer.info.render.calls, thin: rig.moving || slow }),
    },
  };
}
