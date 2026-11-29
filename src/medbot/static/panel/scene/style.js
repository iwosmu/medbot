// The scene's own CSS: what it puts into its container and nobody else
// styles. As a string in a <style>, so it is there with the first picture
// and scene/perf.html needs no second file.
//
// Nothing here is about the pins: their look is panel.css's (the menu
// package), all of it.

export const STYLE = `
.scene-canvas { position: absolute; inset: 0; width: 100%; height: 100%; display: block; outline: none; touch-action: none; }
/* A layer of its own: the pins' z-index (CSS2DRenderer sets one on each) orders them among themselves, and never puts one over the view buttons. */
.scene-labels { position: absolute; inset: 0; pointer-events: none; isolation: isolate; }
.scene-note { position: absolute; left: 0; right: 0; top: 45%; margin: 0; text-align: center; color: var(--text-2); pointer-events: none; }

/* Why the clean model is a fallback: one quiet line at the top left of the view, across from the buttons. */
.scene-caption[hidden] { display: none; }
.scene-caption {
  position: absolute; left: 12px; top: 12px; margin: 0; max-width: min(460px, calc(100% - 280px));
  padding: 5px 10px; font: 400 12px/16px var(--font, system-ui); color: var(--text-2);
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-s, 8px); pointer-events: none;
}

/* Model, Scan, Points and 3D, Top, Fit: two small quiet groups in the corner. */
.scene-corner { position: absolute; top: 12px; right: 12px; display: flex; gap: 8px; }
.scene-views[hidden] { display: none; }
.scene-views {
  display: flex; padding: 2px; gap: 2px;
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-s, 8px);
  box-shadow: 0 1px 2px rgb(0 0 0 / .04);
}
.scene-views button {
  appearance: none; border: 0; margin: 0; padding: 4px 10px; min-width: 40px;
  font: 500 12px/16px var(--font, system-ui); color: var(--text-2); background: transparent;
  border-radius: calc(var(--radius-s, 8px) - 3px); cursor: pointer;
  transition: background var(--fast, 160ms) var(--ease, ease), color var(--fast, 160ms) var(--ease, ease);
}
.scene-views button:hover { background: var(--surface-2); color: var(--text); }
.scene-views button[aria-pressed="true"] { background: var(--accent-soft); color: var(--accent-strong); }
.scene-views button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

/* The floor switch (floors.js): the building's floors, the top level first, at the right edge of the stage. */
.scene-floors[hidden] { display: none; }
.scene-floors {
  position: absolute; right: 12px; top: 50%; transform: translateY(-50%);
  display: flex; flex-direction: column; padding: 2px; gap: 2px;
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-s, 8px);
  box-shadow: 0 1px 2px rgb(0 0 0 / .04);
}
.scene-floors button {
  appearance: none; border: 0; margin: 0; padding: 6px 10px; min-width: 64px; text-align: left;
  font: 500 12px/16px var(--font, system-ui); color: var(--text-2); background: transparent; white-space: nowrap;
  border-radius: calc(var(--radius-s, 8px) - 3px); cursor: pointer;
  transition: background var(--fast, 160ms) var(--ease, ease), color var(--fast, 160ms) var(--ease, ease);
}
.scene-floors button:hover { background: var(--surface-2); color: var(--text); }
.scene-floors button[aria-pressed="true"] { background: var(--accent-soft); color: var(--accent-strong); }
.scene-floors button[aria-disabled="true"] { color: var(--text-3); cursor: not-allowed; }
.scene-floors button[aria-disabled="true"]:hover { background: transparent; }
.scene-floors button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }

/* A floor's name at its plate's corner in the Stack view: a click shows that floor. */
.floor-plate {
  pointer-events: auto; appearance: none; margin: 0 0 0 4px; padding: 3px 8px; display: flex; gap: 6px; align-items: baseline;
  font: 600 12px/16px var(--font, system-ui); color: var(--text-2); white-space: nowrap; cursor: pointer;
  background: var(--surface); border: 1px solid var(--line); border-radius: 999px; box-shadow: 0 1px 2px rgb(0 0 0 / .06);
  transition: color var(--fast, 160ms) var(--ease, ease), border-color var(--fast, 160ms) var(--ease, ease);
}
.floor-plate:hover { color: var(--text); border-color: var(--text-3); }
.floor-plate.is-current { color: var(--accent-strong); border-color: var(--accent); }
.floor-plate__note { font-weight: 400; color: var(--text-3); }
.floor-plate__note:empty { display: none; }
.floor-plate:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
/* A narrow stage: under the view buttons, in a row, above the camera card. */
@media (max-width: 720px) {
  .scene-floors { top: 48px; transform: none; flex-direction: row; }
  .scene-floors button { min-width: 0; }
}
@media (prefers-reduced-motion: reduce) { .scene-floors button, .floor-plate { transition: none; } }

`;
