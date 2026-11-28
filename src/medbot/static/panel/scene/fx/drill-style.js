// The look of the fire drill's marks over the scene (scene/fx/drill.js). Light and quiet, as the panel is; the
// alarm's strobe is slow (1 a second) and small. Only transform, opacity and box-shadow move.

export const DRILL_STYLE = `
.drill-banner[hidden] { display: none; }
.drill-banner {
  position: absolute; left: 12px; top: 12px; z-index: 2; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  max-width: min(560px, calc(100% - 290px)); padding: 6px 12px 6px 6px; pointer-events: none;
  font: 500 12px/16px var(--font, system-ui); color: var(--text); font-variant-numeric: tabular-nums;
  background: var(--surface, #FFFFFF); border: 1px solid color-mix(in srgb, var(--bad, #FF453A) 40%, var(--line, #E3E3E8));
  border-radius: 10px; box-shadow: var(--shadow);
}
.drill-banner__mark {
  padding: 2px 7px; border-radius: 6px; background: var(--bad-strong, #C0271D); color: #FFFFFF;
  font: 700 10.5px/14px var(--font, system-ui); letter-spacing: .06em; text-transform: uppercase;
}
.drill-banner__note { flex-basis: 100%; padding-left: 2px; color: var(--text-2); font-weight: 400; font-size: 11px; }
:root[data-drill] .scene-caption { top: 74px; }
/* A narrow view (a phone): the mark and the time only, under the view buttons. */
.drill-banner.is-narrow { left: 8px; top: 52px; max-width: calc(100% - 16px); padding: 4px 8px 4px 4px; gap: 4px; flex-direction: column; align-items: flex-start; }
.drill-banner.is-narrow .drill-banner__text { white-space: nowrap; padding-left: 2px; }
.drill-banner.is-narrow .drill-banner__note { display: none; }
.drill-banner.is-narrow .drill-banner__text { font-size: 11px; }

/* The fire's own label: a warm dot and its size. */
.drill-fire {
  display: flex; align-items: center; gap: 6px; translate: 0 -30px; padding: 3px 9px 3px 7px; white-space: nowrap; pointer-events: none;
  font: 600 11.5px/16px var(--font, system-ui); color: #8A2A0E; font-variant-numeric: tabular-nums;
  background: #FFF7F0; border: 1px solid #F2C3A6; border-radius: 999px; box-shadow: 0 2px 10px rgb(180 60 20 / .16);
}
.drill-fire::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: #F06A24; box-shadow: 0 0 0 3px rgb(240 106 36 / .2); }
.drill-ext, .drill-exit {
  translate: 0 28px; padding: 2px 8px; white-space: nowrap; pointer-events: none; border-radius: 999px;
  font: 500 11px/16px var(--font, system-ui); background: var(--surface, #FFFFFF); border: 1px solid var(--line, #E3E3E8); color: var(--text-2);
}
.drill-exit { translate: calc(50% + 18px) 0; color: var(--bad-strong, #C0271D); border-color: color-mix(in srgb, var(--bad, #FF453A) 45%, var(--line, #E3E3E8)); font-weight: 600; }

/* A detector trips: one ring that grows and fades. */
.drill-trip { width: 0; height: 0; pointer-events: none; }
.drill-trip::before {
  content: ""; position: absolute; left: -18px; top: -18px; width: 36px; height: 36px; border-radius: 50%;
  border: 2px solid #E07800; opacity: 0; animation: drill-trip 1.4s cubic-bezier(.2, .7, .3, 1) forwards;
}
@keyframes drill-trip { 0% { opacity: .9; scale: .3; } 100% { opacity: 0; scale: 1.6; } }

/* The alarm: a strobe at each fire alarm place, once a second; the exit signs breathe red. */
.drill-strobe { width: 0; height: 0; pointer-events: none; }
.drill-strobe::before {
  content: ""; position: absolute; left: -20px; top: -20px; width: 40px; height: 40px; border-radius: 50%; opacity: 0;
  background: radial-gradient(circle, rgb(255 255 255 / .95) 0 30%, rgb(255 69 58 / .55) 31% 55%, rgb(255 69 58 / 0) 70%);
}
.drill-strobe.is-on::before { animation: drill-strobe 1s steps(1, end) infinite; }
@keyframes drill-strobe { 0% { opacity: 1; } 12% { opacity: 0; } 100% { opacity: 0; } }
:root[data-drill-alarm] .place[data-kind="exit"] .place-sign { animation: drill-breath 3.2s ease-in-out infinite; }
@keyframes drill-breath {
  0%, 100% { box-shadow: 0 0 0 0 rgb(255 69 58 / 0); }
  50% { box-shadow: 0 0 0 5px rgb(255 69 58 / .35), 0 0 14px 4px rgb(255 69 58 / .25); }
}
@media (prefers-reduced-motion: reduce) {
  .drill-trip::before, .drill-strobe.is-on::before { animation: none; }
  .drill-strobe.is-on::before { opacity: .8; background: radial-gradient(circle, rgb(255 69 58 / .5) 0 40%, rgb(255 69 58 / 0) 70%); }
  :root[data-drill-alarm] .place[data-kind="exit"] .place-sign { animation: none; box-shadow: 0 0 0 4px rgb(255 69 58 / .35); }
}
`;
