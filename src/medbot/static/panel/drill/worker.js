// The fire drill's worker (docs/drill.md): the model and the drill's planner run here, off the page's main
// thread, so the panel's Stop and its pictures never wait for them. It reads nothing from the network and sends
// nothing anywhere: the page gives it the map's cells, it answers with frames.
//
//   page -> worker  {t: "start", map, cells, walkable, fire: {x, y}, seed, places}   the run is worked out at once
//                   {t: "frame", id, time, from: {x, y} | null}                      the state at that time
//                   {t: "stop"}
//   worker -> page  {t: "ready", ...}   or {t: "failed", why}
//                   {t: "frame", id, time, q, smoke, heat (bytes over the box), open, tripped, alarm, route}
//
// The same module serves in the page when a Worker cannot be made (serve() with a stand-in port).

import { gridFromMap, runDrill, DURATION_S, KEY_S, CLOSED_OD, OD_FULL, HEAT_FULL_C, HEAD_SPACING_M, DETECTOR_SPACING_M } from "./model.js";
import { planWay, drillRoute } from "./plan.js";

const REPLAN_M = 0.3; // the person or the robot moved this far: plan the way out again

export function serve(port) {
  let run = null, sim = null, grid = null, plan = null, planKey = "";

  function start(m) {
    try {
      grid = gridFromMap(m.map, new Uint8Array(m.cells), m.walkable ? new Uint8Array(m.walkable) : null);
      const began = Date.now();
      run = runDrill({ grid, fire: m.fire, seed: m.seed, places: m.places || [] }, DURATION_S);
      sim = run.sim; // at the end of the run: what acted, and when, is read here before going back to the start
      plan = null;
      planKey = "";
      const b = sim.box;
      port.postMessage({
        t: "ready", ms: Date.now() - began, duration: DURATION_S, seed: m.seed,
        grid: { w: grid.w, h: grid.h, cell: grid.cell, x0: grid.x0, y0: grid.y0 }, box: b,
        fire: { x: sim.fire.x, y: sim.fire.y },
        heads: sim.heads.map((h) => ({ id: h.id, x: h.x, y: h.y })), detectors: sim.detectors.map((d) => ({ id: d.id, x: d.x, y: d.y })),
        sounders: sim.sounders, extinguishers: sim.extinguishers, exits: sim.exits,
        events: run.events, spacing: { heads: HEAD_SPACING_M, detectors: DETECTOR_SPACING_M },
        // The heads and detectors that ever act, and when: the time line and the drawing read these.
        opens: sim.heads.filter((h) => h.openAt != null).map((h) => ({ id: h.id, n: h.n, at: h.openAt, x: h.x, y: h.y })),
        trips: sim.detectors.filter((d) => d.trippedAt != null).map((d) => ({ id: d.id, n: d.n, at: d.trippedAt, x: d.x, y: d.y })),
        alarmAt: sim.alarmAt,
      });
      // The run above went to its end: back to the start for playing.
      sim.load(run.keys[0]);
    } catch (e) {
      run = sim = null;
      port.postMessage({ t: "failed", why: e && e.message ? e.message : String(e) });
    }
  }

  function frame(m) {
    if (!sim) return;
    const time = Math.max(0, Math.min(DURATION_S, m.time));
    // Back in time, or far ahead: from the saved state just before it.
    if (time < sim.t - 1e-6 || time - sim.t > KEY_S) sim.load(run.keys[Math.floor(time / KEY_S)]);
    sim.stepTo(time);
    const b = sim.box, g = grid, smoke = new Uint8Array(b.w * b.h), heat = new Uint8Array(b.w * b.h);
    let closedCount = 0;
    for (let r = 0; r < b.h; r++) {
      for (let c = 0; c < b.w; c++) {
        const i = (b.r0 + r) * g.w + b.c0 + c, o = r * b.w + c;
        const od = sim.smoke[i];
        if (od >= CLOSED_OD) closedCount++;
        smoke[o] = Math.min(255, Math.round((od / OD_FULL) * 255));
        heat[o] = Math.min(255, Math.round(((sim.gas(i) - 20) / HEAT_FULL_C) * 255));
      }
    }
    // The way out, planned again when the smoke closed more floor or the start moved.
    let route = null;
    if (m.from && sim.exits.length) {
      const key = closedCount + ":" + (Math.round(m.from.x / REPLAN_M) | 0) + ":" + (Math.round(m.from.y / REPLAN_M) | 0);
      if (key !== planKey || !plan) {
        planKey = key;
        plan = planWay(g, closedCount ? sim.closed() : null, m.from, sim.exits);
      }
      route = drillRoute(plan);
    }
    port.postMessage({
      t: "frame", id: m.id, time: sim.t, q: sim.q(), alarm: sim.alarmAt != null && sim.t >= sim.alarmAt,
      open: sim.heads.filter((h) => h.openAt != null).map((h) => h.id), tripped: sim.detectors.filter((d) => d.trippedAt != null).map((d) => d.id),
      closedM2: closedCount * g.cell * g.cell, smoke, heat, route,
    }, [smoke.buffer, heat.buffer]);
  }

  port.onmessage = (e) => {
    const m = e.data;
    if (m.t === "start") start(m);
    else if (m.t === "frame") frame(m);
    else if (m.t === "stop") { run = sim = grid = plan = null; }
  };
}

// In a worker: serve the page. Imported in the page (for the fallback), this does nothing.
if (typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope) serve(self);
