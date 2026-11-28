// The scene's own CSS: what it puts into its container and nobody else
// styles. As a string in a <style>, so it is there with the first picture
// and scene/perf.html needs no second file.
//
// The pins' look is the menu package's (panel.css). The rules for .pin here
// are a plain stand-in so a pin can be seen without it. Each is inside
// :where(), which weighs nothing: any rule of panel.css wins.

export const STYLE = `
.scene-canvas { position: absolute; inset: 0; width: 100%; height: 100%; display: block; outline: none; touch-action: none; }
.scene-labels { position: absolute; inset: 0; pointer-events: none; }
.scene-note { position: absolute; left: 0; right: 0; top: 45%; margin: 0; text-align: center; color: var(--text-2); pointer-events: none; }

/* 3D, Top, Fit: one small quiet group in the corner. */
.scene-views {
  position: absolute; top: 12px; right: 12px; display: flex; padding: 2px; gap: 2px;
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

:where(.pin) { width: 14px; height: 14px; cursor: grab; --pin: var(--text); }
:where(.pin--fire) { --pin: var(--fire); }
:where(.pin--casualty) { --pin: var(--casualty); }
:where(.pin--hazard) { --pin: var(--hazard); }
:where(.pin--blocked) { --pin: var(--blocked); }
:where(.pin--access-point) { --pin: var(--access-point); }
:where(.pin--note) { --pin: var(--note); }
:where(.pin i) { display: block; width: 100%; height: 100%; border-radius: 50%; background: var(--pin); box-shadow: 0 0 0 2px var(--surface), 0 1px 4px rgb(0 0 0 / .25); }
:where(.pin span) {
  position: absolute; left: calc(100% + 7px); top: 50%; transform: translateY(-50%); white-space: nowrap;
  padding: 1px 6px; border-radius: 6px; font: 500 12px/18px var(--font, system-ui); color: var(--text);
  background: rgb(255 255 255 / .86);
}
:where(.pin.is-selected i) { box-shadow: 0 0 0 2px var(--surface), 0 0 0 4px var(--pin); }
:where(.pin.is-dragging) { cursor: grabbing; }
:where(.pin--ghost) { opacity: .55; }
`;
