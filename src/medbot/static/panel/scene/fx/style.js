// The look of what scene/fx/ puts over the scene: the labels that ride the paths, the ring at the place.
// As a string in a <style>, as scene/style.js is. Only transform and opacity move: the compositor's, not the scene's.

export const FX_STYLE = `
.fx-label {
  --tone: var(--place-route-exit, #1D1D1F);
  display: flex; align-items: center; gap: 6px; padding: 2px 8px 2px 6px; white-space: nowrap;
  font: 500 11px/16px var(--font, system-ui); color: var(--text-2); font-variant-numeric: tabular-nums;
  background: color-mix(in srgb, var(--surface, #FFFFFF) 92%, transparent); border: 1px solid var(--line, #E3E3E8);
  border-radius: 999px; pointer-events: none; box-shadow: 0 1px 2px rgb(0 0 0 / .05);
  transition: opacity var(--fast, 160ms) var(--ease, ease);
}
.fx-label--aed { --tone: var(--place-route-aed, #00804A); }
.fx-label--bleed { --tone: var(--place-route-bleed, #C8102E); }
.fx-label__dot { width: 6px; height: 6px; border-radius: 50%; background: var(--tone); flex: none; }
.fx-label.is-strong {
  padding: 4px 10px 4px 8px; font: 600 12px/16px var(--font, system-ui); color: var(--text);
  background: var(--surface, #FFFFFF); border-color: color-mix(in srgb, var(--tone) 45%, var(--line, #E3E3E8));
  box-shadow: 0 1px 2px rgb(0 0 0 / .06), 0 6px 18px rgb(0 0 0 / .08);
}
.fx-label.is-strong .fx-label__dot { width: 8px; height: 8px; box-shadow: 0 0 0 3px color-mix(in srgb, var(--tone) 18%, transparent); }
.fx-label.is-warn { color: var(--bad-strong, #C0271D); }
:root[data-places="off"] .fx-label, :root[data-places="off"] .fx-ring { display: none !important; }

/* The place's ring: two soft rings that grow and fade, one after the other. Nothing at rest under reduced motion. */
.fx-ring { --tone: var(--place-route-exit, #1D1D1F); width: 0; height: 0; pointer-events: none; }
.fx-ring--aed { --tone: var(--place-route-aed, #00804A); }
.fx-ring--bleed { --tone: var(--place-route-bleed, #C8102E); }
.fx-ring::before, .fx-ring::after {
  content: ""; position: absolute; left: -22px; top: -22px; width: 44px; height: 44px; border-radius: 50%;
  border: 2px solid var(--tone); opacity: 0; scale: .5;
}
.fx-ring.is-on::before, .fx-ring.is-on::after { animation: fx-ring 2.4s cubic-bezier(.2, .7, .3, 1) infinite; }
.fx-ring.is-on::after { animation-delay: 1.2s; }
@keyframes fx-ring { 0% { opacity: .55; scale: .5; } 100% { opacity: 0; scale: 1.45; } }
:root[data-fx-still] .fx-ring::before, :root[data-fx-still] .fx-ring::after { animation: none; opacity: 0; }
@media (prefers-reduced-motion: reduce) { .fx-ring::before, .fx-ring::after { animation: none !important; opacity: 0; } }
`;
