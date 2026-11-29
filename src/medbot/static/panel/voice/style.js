// The call card's own CSS, as a string in a <style> inside the card, the way the scene brings its
// own (scene/style.js). Everything is made of the panel's parts: its tokens (tokens.css) for every
// colour, radius, shadow and time, and panel.css's own switch, links, small button and lamp, used
// as they are. The head is a section's head (.sec__head): a title, and quiet links beside it.
//
// Stop is the one dark thing on the page. So Talk is light, and green while it is held: green is
// "fine", and here it says "the person hears you".

export const STYLE = `
/* Never taller than the stage: the head (the title, Larger, Hide) and the picture stay where they are, and what
   is under them gives way. First the text of what was said gets shorter; then the body scrolls inside itself. */
.call {
  position: absolute; right: var(--space-4); bottom: var(--space-4); z-index: 5; width: 340px; max-width: calc(100% - 2 * var(--space-4));
  display: flex; flex-direction: column; max-height: calc(100% - 2 * var(--space-4));
  border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow);
  overflow: hidden; transition: opacity var(--fast) var(--ease), width var(--slow) var(--ease);
}
.call.is-large { width: min(760px, calc(100% - 2 * var(--space-4))); }
.call.is-under { opacity: .15; pointer-events: none; }

/* One line: the title, then Record (record-drive.js), then the links. The title gives way last, with an ellipsis. */
.call__head { flex: none; display: flex; align-items: baseline; gap: var(--space-2); padding: var(--space-3) var(--space-4) 10px; white-space: nowrap; }
.call__head h2 { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; font-size: 15px; font-weight: 600; letter-spacing: -0.01em; }

/* The picture's place. Empty, it is the quiet grey of the page's other wells, with a camera on it. */
.call__view { position: relative; flex: none; aspect-ratio: 16 / 9; background: var(--surface-2); border-block: 1px solid var(--line); }
/* The large picture is as large as the stage's height lets it be: it and the body give way together, so the
   controls stay in reach on a low window. Never smaller than the small card's picture. */
.call.is-large .call__view { flex: 0 1 auto; min-height: 190px; }
.call__view video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; background: var(--surface-2); }
.call__empty { position: absolute; inset: 0; display: grid; place-content: center; justify-items: center; gap: var(--space-2); padding: 0 var(--space-4); }
.call__sign { width: 36px; height: 36px; fill: #C7C7CC; } /* a picture, not text: the line under it says the same in words */
.call__note { color: var(--text-2); font-size: 12px; text-align: center; }
/* The simulated view: the scene's picture over the grey, and its name on it, where nobody can miss it. */
.call__sim { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.call__sim[hidden], .call__label[hidden] { display: none; }
.call__label {
  position: absolute; left: var(--space-2); top: var(--space-2); padding: 2px 8px; border-radius: 99px;
  background: rgb(29 29 31 / .72); color: #FFFFFF; font-size: 11px; font-weight: 600; letter-spacing: .01em; pointer-events: auto;
}

.call__body {
  flex: 0 1 auto; min-height: 0; display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-3) var(--space-4) var(--space-4);
  overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: var(--line) transparent;
}
.call__body > *, .call__live > * { flex: none; }
.call__now { display: flex; align-items: baseline; gap: var(--space-2); min-height: 2.8em; font-weight: 500; line-height: 1.4; }
.call__now .lamp { position: relative; top: -1px; }
.call__now .lamp.is-warn, .call-pill .lamp.is-warn { background: var(--warn); }

.call__start {
  height: 44px; border: 0; border-radius: var(--radius); background: var(--accent-strong); color: #FFFFFF;
  font-size: 15px; font-weight: 600; transition: transform var(--fast) var(--ease), background-color var(--fast) var(--ease);
}
.call__start:active { transform: scale(.97); }
.call__start:disabled { background: var(--surface-2); color: var(--text-3); cursor: default; }

.call__live { display: contents; } /* its parts are the body's own rows: one of them, the text, can give way */
.call__line { display: grid; grid-template-columns: 1fr auto; gap: 6px var(--space-2); align-items: baseline; }
.call__line > span:first-child { font-weight: 500; }
.call__state { color: var(--text-2); font-size: 12px; }
.call__state[data-kind="bad"] { color: var(--bad-strong); }
/* The battery's bar, without its slow glide: a voice moves fast. */
.call__level { grid-column: 1 / -1; height: 4px; border-radius: 2px; background: var(--line); overflow: hidden; }
.call__level i { display: block; width: 0; height: 100%; border-radius: inherit; background: var(--accent); }
.call__level.is-silent i { background: var(--text-3); }

/* What was said: a quiet well that scrolls inside itself, as the menu does. The person's words are the dark ones.
   It is the one row of the body that gives way when the stage is low. transcript.js keeps it at its end; the
   browser's own anchoring would hold it at a line while the card changes size (overflow-anchor). */
.call__live > .call__said {
  flex: 0 1 auto; min-height: 56px; max-height: 132px; overflow-y: auto; overflow-anchor: none; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: var(--line) transparent;
  padding: var(--space-2) 10px; border-radius: var(--radius-s); background: var(--surface-2);
}
.call.is-large .call__said { max-height: 240px; }
.call__quiet { color: var(--text-2); font-size: 12px; line-height: 1.45; }
.call__quiet.is-bad { color: var(--bad-strong); }
.call__quiet + .call__turns:not(:empty) { margin-top: var(--space-2); }
.call__turns { display: grid; gap: var(--space-2); }
.call__turn { display: grid; gap: 1px; line-height: 1.4; }
.call__who { color: var(--text-2); font-size: 11px; font-weight: 500; }
.call__turn[data-channel="medic"] .call__words, .call__turn[data-channel="robot"] .call__words { color: var(--text-2); }
.call__turn.is-open .call__words { color: var(--text-3); }
.call__turn.is-open .call__words::after { content: " …"; }

/* As tall as Stop and shaped like it; light where Stop is dark. */
.call__talk {
  display: flex; align-items: center; justify-content: center; gap: 9px; height: 44px;
  border: 0; border-radius: var(--radius); background: var(--surface-2);
  font-size: 15px; font-weight: 600; touch-action: none; user-select: none; -webkit-user-select: none;
  transition: transform var(--fast) var(--ease), background-color var(--fast) var(--ease), color var(--fast) var(--ease);
}
.call__talk kbd { padding: 2px 6px; border: 1px solid #C7C7CC; border-radius: 6px; color: var(--text-2); font: 500 11px/1.2 var(--font); }
.call__talk.is-held { transform: scale(.97); background: var(--accent-strong); color: #FFFFFF; }
.call__talk.is-held kbd { border-color: rgb(255 255 255 / .45); color: #FFFFFF; }
.call__talk:disabled { color: var(--text-3); cursor: default; }
.call__talk:disabled kbd { visibility: hidden; }
.call__take { align-self: flex-start; border-color: var(--warn); }
.call__hint, .call__facts { color: var(--text-2); font-size: 12px; line-height: 1.45; }
.call__hint { margin-top: -4px; }
.call__facts { font-variant-numeric: tabular-nums; }
.call__live > .switch { margin: -4px 0; }
.call__live > .switch + .switch, .call__live > .switch + [hidden] + .switch { margin-top: -10px; } /* the menu's own switch: the words on the left, the switch on the right */
.call__live > .switch:disabled { color: var(--text-3); cursor: default; }
/* The phone's own interview (offline.js): under the link, with a line above it. */
.call__offline { display: grid; gap: var(--space-2); padding-top: var(--space-3); border-top: 1px solid var(--line); }
.call__offline > .switch { margin: -4px 0; }
.call__offline-list { display: grid; gap: var(--space-2); max-height: 220px; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: var(--line) transparent; }
.call.is-large .call__offline-list { max-height: 360px; }
.call__offline-list:empty { display: none; }
.call__offline-item { display: grid; gap: var(--space-2); padding: var(--space-2) 10px; border-radius: var(--radius-s); background: var(--surface-2); }
.call__offline-head { font-size: 13px; font-weight: 600; }
.call__foot { display: flex; align-items: baseline; justify-content: space-between; gap: var(--space-3); }

.call-pill {
  position: absolute; right: var(--space-4); bottom: var(--space-4); z-index: 5; display: flex; align-items: center; gap: var(--space-2);
  height: 34px; padding: 0 var(--space-3); border: 1px solid var(--line); border-radius: 99px; background: var(--surface);
  box-shadow: var(--shadow); font-size: 12px; font-weight: 500;
}

/* Camera + interview focus view (?view=interview or Focus button): hides the map and sidebar for clean viewing/recording. */
body.is-interview-focus #menu,
body.is-interview-focus #scene,
body.is-interview-focus #stage > :not(.call) { display: none !important; }
body.is-interview-focus { background: var(--surface); }
body.is-interview-focus #stage {
  position: fixed; inset: 0; display: block; padding: 0;
  background: var(--surface); overflow: hidden;
}
.call.is-focus {
  position: static; width: 100%; max-width: none; height: 100%; max-height: none;
  border: 0; border-radius: 0; box-shadow: none;
  display: grid; grid-template-columns: minmax(0, 1fr) clamp(340px, 24vw, 460px); grid-template-rows: auto minmax(0, 1fr);
}
.call.is-focus .call__head { grid-column: 1 / -1; gap: var(--space-3); border-bottom: 1px solid var(--line); padding: var(--space-3) var(--space-5); }
.call.is-focus .call__head h2 { font-size: 16px; }
.call.is-focus .call__view { aspect-ratio: auto; height: 100%; min-height: 0; border-block: 0; border-right: 1px solid var(--line); background: #0E0F12; }
.call.is-focus .call__view video { background: #0E0F12; object-fit: contain; }
.call.is-focus .call__body { display: flex; flex-direction: column; min-height: 0; overflow-y: auto; padding: var(--space-4) var(--space-5); gap: var(--space-3); }
.call.is-focus .call__live { flex: 1 1 auto; display: flex; flex-direction: column; min-height: 0; gap: var(--space-3); }
.call.is-focus .call__live:not([hidden]) ~ .call__offline { display: none; }
.call.is-focus .call__said { flex: 1 1 auto; min-height: 260px; max-height: none; padding: var(--space-3); font-size: 14px; }
.call.is-focus .call__offline { flex: 0 1 auto; display: flex; flex-direction: column; min-height: 0; } /* it gives way here, and its list scrolls inside itself */
.call.is-focus .call__offline-list { max-height: none; overflow-y: auto; }
@media (max-width: 900px) {
  body.is-interview-focus #stage { padding: 0; overflow: auto; }
  .call.is-focus { width: 100%; max-width: 100%; height: auto; min-height: 100%; max-height: none; grid-template-columns: minmax(0, 1fr); grid-template-rows: auto auto auto; box-sizing: border-box; }
  .call.is-focus .call__head { padding: var(--space-3); }
  .call.is-focus .call__view { aspect-ratio: 16 / 9; height: auto; min-height: 0; border-right: 0; border-bottom: 1px solid var(--line); }
  .call.is-focus .call__body { min-width: 0; padding: var(--space-3); }
}
`;
