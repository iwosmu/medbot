// The fire drill card's look (drill/card.js), in the panel's own tokens. As a string in a <style>, as the scene's is.

export const CARD_STYLE = `
.drill-mark {
  padding: 2px 7px; border-radius: 6px; background: var(--bad-strong, #C0271D); color: #FFFFFF;
  font: 700 10.5px/14px var(--font, system-ui); letter-spacing: .06em; text-transform: uppercase;
}
.drill-intro, .drill-ask, .drill-why { margin: 0 0 var(--space-3); color: var(--text-2); line-height: 1.45; }
.drill-why { color: var(--bad-strong); }
.drill-ask__row { display: flex; align-items: center; gap: var(--space-2); justify-content: space-between; }
.drill-ask__row[hidden], .drill-run[hidden], .drill-logbox[hidden] { display: none; }
.drill-ask { margin: 0; color: var(--text); }

.drill-time { display: flex; align-items: center; gap: var(--space-2); }
.drill-play {
  flex: none; width: 44px; height: 44px; display: grid; place-items: center; border: 0; border-radius: var(--radius);
  background: var(--text); color: #FFFFFF; cursor: pointer; transition: transform var(--fast) var(--ease);
}
.drill-play__icon { width: 16px; height: 16px; background: currentColor; clip-path: polygon(31% 22%, 31% 78%, 75% 50%); }
.drill-play[data-icon="true"] .drill-play__icon {
  clip-path: none; background: linear-gradient(currentColor, currentColor) 4.5px 3.5px / 2.5px 9px no-repeat,
    linear-gradient(currentColor, currentColor) 9px 3.5px / 2.5px 9px no-repeat;
}
.drill-play:active { transform: scale(.96); }
.drill-play:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.drill-clock { flex: 1; font: 600 15px/20px var(--font); font-variant-numeric: tabular-nums; }
.drill-clock__whole { color: var(--text-3); font-weight: 400; }
.drill-speed { height: 36px; }

.drill-line { position: relative; height: 34px; margin: var(--space-3) 0 var(--space-1); }
.drill-line__track { position: absolute; left: 0; right: 0; top: 15px; height: 4px; border-radius: 2px; background: var(--surface-2); overflow: hidden; }
.drill-line__done { height: 100%; width: 0; background: var(--text-3); }
.drill-line__ticks { position: absolute; inset: 0; pointer-events: none; }
.drill-tick {
  position: absolute; top: 8px; width: 4px; height: 18px; margin-left: -2px; padding: 0; border: 0; border-radius: 2px;
  background: var(--text-3); opacity: .45; pointer-events: auto; cursor: pointer;
}
.drill-tick.is-past { opacity: 1; }
.drill-tick--fire { background: #F06A24; }
.drill-tick--detector { background: #E07800; }
.drill-tick--alarm { background: var(--bad-strong); height: 22px; top: 6px; }
.drill-tick--head, .drill-tick--controlled { background: #1F78D8; }
.drill-tick--controlled { height: 22px; top: 6px; }
.drill-line__range { position: absolute; inset: 0; width: 100%; margin: 0; opacity: 0; cursor: pointer; }
.drill-line:has(.drill-line__range:focus-visible) .drill-line__track { outline: 2px solid var(--accent); outline-offset: 3px; }

.drill-events { display: flex; flex-wrap: wrap; gap: 4px; margin: 0 0 var(--space-3); padding: 0; list-style: none; }
.drill-event button {
  border: 1px solid var(--line); background: var(--surface); color: var(--text-3); border-radius: 999px;
  padding: 1px 8px; font: 500 11px/16px var(--font); font-variant-numeric: tabular-nums; cursor: pointer;
}
.drill-event--more span { color: var(--text-3); font-size: 11px; line-height: 18px; padding: 0 4px; }
.drill-event.is-past button { color: var(--text); border-color: color-mix(in srgb, var(--text) 18%, var(--line)); }
.drill-event--alarm.is-past button { color: var(--bad-strong); }
.drill-event--head.is-past button, .drill-event--controlled.is-past button { color: #155FAE; }
.drill-event--detector.is-past button { color: #9A5300; }

.drill-facts { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 0 0 var(--space-3); font-size: 13px; line-height: 1.4; }
.drill-facts dt { color: var(--text-2); }
.drill-facts dd { margin: 0; font-variant-numeric: tabular-nums; }
.drill-facts dd.is-warn { color: var(--bad-strong); font-weight: 600; }
.drill-foot { display: flex; justify-content: flex-end; }
.drill-note { margin: var(--space-2) 0 0; color: var(--text-3); font-size: 11.5px; line-height: 1.4; }

.drill-logbox { margin-top: var(--space-3); }
.drill-logbox summary { cursor: pointer; color: var(--text-2); font-size: 13px; }
.drill-log { margin: var(--space-2) 0 0; padding: 0; list-style: none; max-height: 180px; overflow: auto; }
.drill-log__line { display: flex; gap: 8px; align-items: baseline; padding: 3px 0; font-size: 12.5px; border-top: 1px solid var(--line); }
.drill-log__line time { color: var(--text-3); font-variant-numeric: tabular-nums; }
.drill-log__sim { flex: none; padding: 0 4px; border-radius: 4px; background: var(--bad-strong); color: #FFFFFF; font: 700 9.5px/14px var(--font); letter-spacing: .05em; }
`;
