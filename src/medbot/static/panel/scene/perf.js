// Measures the scene (scene/perf.html): makes a cloud of 1.2 M and of 2 M
// points in the contract's format in memory, hands it to the real scene as
// the panel would (through `state`, as addresses to fetch), turns the
// camera around it for 10 s, and prints
//
//   the time to the first picture: from the moment the scene is told of the
//     cloud to the moment the first frame with its points is on the
//     graphics card (fetch, decode, upload, draw);
//   the share of frames under 16.7 ms during the orbit.
//
// The gate (docs/panel/CONTRACTS.md §6): under 3 s, and 95 % of the frames.
//
// A frame's time is the time from one animation frame to the next. A
// browser that waits for the screen gives 16.67 ms for every good frame at
// 60 Hz, sometimes a hair more: so the share is counted against 16.7 ms as
// the gate says, and against 17.7 ms too, and both are printed. The time
// the scene itself spends in a frame is printed beside them.
//
// With ?real=1 nothing is made: the page asks the server for its own map and
// cloud, as the panel does, and measures those. There the time to the first
// picture is also counted from the moment the page was opened. The orbit is
// measured with the look the panel shows by itself: the clean model
// (scene/model.js) when the map has one, else the scan's surface
// (scene/mesh.js), else the points; and the time until that look is drawn
// is printed too. ?look=clean, ?look=scan or ?look=points measures that one.
//
// This page writes to `state` in the place of api.js. Nothing else does.

import { state, emit } from "../state.js";
import { createScene } from "./index.js";
import { generateCloud } from "./gen.js";

const query = new URLSearchParams(location.search);
const SECONDS = +(query.get("seconds") || 10);
const SIZES = query.get("points") ? [+query.get("points")] : [1_200_000, 2_000_000];
const HOLD = query.has("hold"), REAL = query.has("real");
const LOOK = { clean: "clean", scan: "solid", points: "points" }[query.get("look")] || null; // as the scene names its looks
const out = document.getElementById("out");
const lines = [];
const say = (text) => { lines.push(text); out.textContent = lines.join("\n"); console.log(text); };
const frame = () => new Promise((done) => requestAnimationFrame(done));
const ms = (v) => v.toFixed(1) + " ms";

state.layers = { ...state.layers, ceiling: query.get("ceiling") === "1", color: query.get("color") !== "0" };
const scene = createScene(document.getElementById("scene"));
const { probe } = scene;
if (!probe) {
  say("No WebGL in this browser: nothing to measure.");
  throw new Error("no WebGL");
}
const gl = probe.renderer.getContext();
const info = gl.getExtension("WEBGL_debug_renderer_info");
const pixel = new Uint8Array(4);
// Reading one pixel back makes the browser wait until the graphics card has drawn everything asked so far.
const settle = () => gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);

say("graphics   " + (info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)));
say("picture    " + gl.drawingBufferWidth + " × " + gl.drawingBufferHeight + " px, pixel ratio " + probe.renderer.getPixelRatio());

const share = (list, under) => (100 * list.filter((v) => v < under).length) / list.length;
const sorted = (list) => list.slice().sort((a, b) => a - b);
const at = (list, q) => sorted(list)[Math.min(list.length - 1, Math.floor(q * list.length))];

// A cloud made here, of `count` points; or, with no count, the server's own map and cloud.
async function measure(count) {
  say("");
  let began = performance.now(), map, facts;
  if (count) {
    const made = generateCloud(count);
    say((count / 1e6).toFixed(1) + " M points  made in " + Math.round(performance.now() - began) + " ms (not counted): "
      + made.facts.ranges.coarse + " coarse, " + made.facts.ranges.medium + " medium, " + made.facts.ranges.below_ceiling + " under the ceiling");
    const address = (bytes) => URL.createObjectURL(new Blob([bytes]));
    map = { ...made.map, cells: address(made.cells), walkable: address(made.walkable) };
    facts = { ...made.facts, points: address(made.points) };
  } else {
    // As api.js loads them.
    map = (await (await fetch("/api/map")).json()).map;
    facts = (await (await fetch("/api/map/cloud")).json()).cloud;
    if (!map || !facts) return say("The server has no map with a cloud: start medbot with --map, beside a .cloud.json."), null;
    map = { ...map, walkable: "/api/twin/walkable" };
    say("the server's cloud  " + facts.count + " points: " + facts.ranges.coarse + " coarse, " + facts.ranges.medium + " medium, " + facts.ranges.below_ceiling + " under the ceiling"
      + "; map " + (map.display_name || map.name) + ", " + map.width + " × " + map.height + " cells");
  }

  // The map first. For a made cloud a rest too, so the cloud's time is the cloud's alone.
  state.map = map;
  emit("map", state.map);
  state.cloud = null;
  emit("cloud", null);
  if (count) {
    await new Promise((done) => setTimeout(done, 400));
    await frame();
  }

  began = performance.now();
  state.cloud = facts;
  emit("cloud", state.cloud);
  // The points, or a model when it came before them (the clean model does: it is a few kilobytes).
  while (!probe.stats().points && !probe.stats().triangles && !probe.stats().clean) await frame();
  settle();
  const first = performance.now() - began, sinceOpen = performance.now();
  say("  first picture      " + Math.round(first) + " ms" + (first < 3000 ? "" : "   OVER 3 s")
    + (count ? "" : "; " + Math.round(sinceOpen) + " ms after the page was opened" + (sinceOpen < 3000 ? "" : "   OVER 3 s")));
  const result = { points: facts.count, firstPictureMs: Math.round(first), ranges: facts.ranges };
  if (!count) result.firstPictureSinceOpenMs = Math.round(sinceOpen);
  // The models, when the map has them: the scene asked for them itself when the map came.
  const asked = async (address, key) => {
    if (count) return null;
    const url = new URL(address, location.origin);  // only this page's own server: never another host
    if (url.origin !== location.origin) throw new Error(address + " is not on this page's server");
    return (await (await fetch(url)).json().catch(() => ({})))[key];
  };
  const clean = await asked("/api/map/model", "model"), model = await asked("/api/map/mesh", "mesh");
  const look = LOOK || (clean ? "clean" : model ? "solid" : "points");
  if ((look === "clean" && !clean) || (look === "solid" && !model)) return say("The server's map has no such look: " + query.get("look")), null;
  // Asked for as the look's button does. The scan's surface is fetched when it is first shown.
  if (!count) {
    while (!probe.looks()[look]) await frame();
    probe.setLook(look);
  }
  result.look = look;
  if (look === "clean") {
    while (!probe.stats().clean) await frame();
    settle();
    const here = performance.now();
    say("  the clean model    " + clean.walls.length + " walls, " + clean.floor.length + " floor polygons, " + clean.things.length + " things, " + probe.stats().clean + " triangles built here: drawn "
      + Math.round(here) + " ms after the page was opened" + (here < 3000 ? "" : "   OVER 3 s"));
    Object.assign(result, { walls: clean.walls.length, things: clean.things.length, cleanSinceOpenMs: Math.round(here) });
  }
  if (look === "solid") {
    while (!probe.stats().triangles) await frame();
    settle();
    const here = performance.now();
    say("  the scan's surface " + model.triangles + " triangles, " + (model.bytes / 1e6).toFixed(1) + " MB: drawn " + Math.round(here) + " ms after the page was opened" + (here < 3000 ? "" : "   OVER 3 s"));
    Object.assign(result, { triangles: model.triangles, modelBytes: model.bytes, modelSinceOpenMs: Math.round(here) });
  }
  if (HOLD) return result;

  // At rest: all the points under the ceiling (or all, with the ceiling on). One picture, timed to the end.
  await new Promise((done) => setTimeout(done, 400));
  await frame();
  const resting = probe.stats().points, restingTriangles = probe.stats().triangles || probe.stats().clean, rests = [];
  for (let i = 0; i < 9; i++) {
    began = performance.now();
    probe.draw();
    settle();
    rests.push(performance.now() - began);
  }

  // The orbit: once around in SECONDS, a step each frame, as a steady drag would turn it.
  const gaps = [], draws = [];
  let last = await frame(), moving = 0;
  const start = last;
  for (;;) {
    const now = await frame();
    gaps.push(now - last);
    probe.orbit(((now - last) / 1000) * ((2 * Math.PI) / SECONDS));
    const stats = probe.stats();
    draws.push(stats.drawMs);
    moving = stats.points;
    last = now;
    if (now - start >= SECONDS * 1000) break;
  }
  settle();
  Object.assign(result, {
    seconds: SECONDS, frames: gaps.length, fps: +(gaps.length / SECONDS).toFixed(1),
    pointsAtRest: resting, pointsMoving: moving, restPictureMs: +at(rests, 0.5).toFixed(2),
    under16_7: +share(gaps, 16.7).toFixed(1), under17_7: +share(gaps, 17.7).toFixed(1),
    medianMs: +at(gaps, 0.5).toFixed(2), p95Ms: +at(gaps, 0.95).toFixed(2), p99Ms: +at(gaps, 0.99).toFixed(2), worstMs: +at(gaps, 1).toFixed(2),
    sceneMedianMs: +at(draws, 0.5).toFixed(2), sceneP95Ms: +at(draws, 0.95).toFixed(2),
  });
  if (restingTriangles) say("  triangles drawn    " + restingTriangles + ", at rest and while the camera moves (the points are not drawn under a model)");
  else say("  points drawn       " + resting + " at rest, " + moving + " while the camera moves");
  result.trianglesDrawn = restingTriangles;
  say("  one picture at rest " + ms(result.restPictureMs) + " (all its points, to the end of the graphics card's work; median of 9)");
  say("  orbit, " + SECONDS + " s        " + gaps.length + " frames, " + result.fps + " a second");
  say("  frames < 16.7 ms   " + result.under16_7 + " %" + (result.under16_7 >= 95 ? "" : "   UNDER 95 %") + "      (< 17.7 ms: " + result.under17_7 + " %)");
  say("  frame time         median " + ms(result.medianMs) + ", 95th " + ms(result.p95Ms) + ", 99th " + ms(result.p99Ms) + ", worst " + ms(result.worstMs));
  say("  the scene's part   median " + ms(result.sceneMedianMs) + ", 95th " + ms(result.sceneP95Ms) + " (its own code in a frame; the graphics card works after it)");
  return result;
}

const results = [];
for (const count of REAL ? [0] : SIZES) results.push(await measure(count));
say("");
say(HOLD ? "The cloud stays. Drag to turn, scroll to zoom." : "Done.");
// For a script that drives this page.
window.perfScene = scene;
window.perfResults = { graphics: lines[0].slice(11), picture: lines[1].slice(11), results };
