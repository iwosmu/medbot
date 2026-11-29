// "Ways out"'s worker: the floor's grid, the field to the nearest exit and the arrows (field.js), off the page's
// main thread. It reads nothing from the network and sends nothing anywhere: the page gives it the map's cells.
//
//   page -> worker  {t: "grid", key, map, cells, plan}   a new floor (its cells, and the plan floor's or null)
//                   {t: "exits", id, key, exits}         the arrows for these exits on the grid `key`
//   worker -> page  {t: "arrows", id, key, arrows, flow, exits, ms}  or {t: "failed", id, why}
//                   (flow: field.js flowLines' {points, lengths}, the lines the scene animates)
//
// The same module serves in the page when a Worker cannot be made (serve() with a stand-in port).

import { floorGrid, exitField, arrows, flowLines } from "./field.js";

export function serve(port) {
  let grid = null, gridKey = null, gridMs = 0;
  port.onmessage = (e) => {
    const m = e.data;
    try {
      if (m.t === "grid") {
        const began = performance.now();
        grid = floorGrid(m.map, new Uint8Array(m.cells), m.plan ? new Uint8Array(m.plan) : null);
        gridKey = m.key;
        gridMs = performance.now() - began;
      } else if (m.t === "exits") {
        if (!grid || m.key !== gridKey) return port.postMessage({ t: "failed", id: m.id, why: "no floor yet" });
        const began = performance.now();
        const field = exitField(grid, m.exits);
        const fieldMs = performance.now() - began;
        const out = field.used ? arrows(grid, field) : new Float32Array(0);
        const arrowsMs = performance.now() - began - fieldMs;
        const flow = field.used ? flowLines(grid, field, out) : { points: new Float32Array(0), lengths: new Uint32Array(0) };
        const ms = { grid: gridMs, field: fieldMs, arrows: arrowsMs, flow: performance.now() - began - fieldMs - arrowsMs };
        port.postMessage({ t: "arrows", id: m.id, key: m.key, arrows: out, flow, exits: field.used, ms, cells: grid.w * grid.h }, [out.buffer, flow.points.buffer, flow.lengths.buffer]);
      }
    } catch (err) {
      port.postMessage({ t: "failed", id: m.id, why: err && err.message ? err.message : String(err) });
    }
  };
}

// In a worker: serve the page. Imported in the page (for the fallback), this does nothing.
if (typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope) serve(self);
