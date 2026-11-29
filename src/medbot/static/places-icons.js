// The places' signs (src/medbot/places.py): one small picture for each kind, drawn here, nothing from the
// network. A white glyph on a rounded square in the kind's tone, as the building's own safety signs are:
// green for a way out and for first aid, red for fire equipment and the Stop the bleed kit, dark for stairs and the elevator. The
// square sets them apart from the incident pins, which are discs.
//
// Shared by the panel (/panel: the 3D view, the top view, the menu) and the drive page's small map.
// A kind the server knows and this file does not draws a plain sign in its group's tone.

import { own, svgElement } from "./svg.js";

const stroke = (children) => ["g", { fill: "none", stroke: "currentColor", "stroke-width": "1.8", "stroke-linecap": "round", "stroke-linejoin": "round" }, children];

// kind: [tone, the drawing on a 16 x 16 grid (svg.js)]
export const SIGNS = {
  // a person running to a door
  exit: ["safe", [["circle", { cx: "8.4", cy: "2.9", r: "1.6" }], stroke([["path", { d: "M7.7 5.6 6.2 9.2l-2.5 2.3" }], ["path", { d: "M6.2 9.2l2.4 1.6-.3 3.3" }], ["path", { d: "M7.7 5.6l2.4 2 1.6-.5" }], ["path", { d: "M7.7 5.6 4.9 6.3 3.8 8" }]]), ["rect", { x: "12.6", y: "1.6", width: "1.8", height: "12.8", rx: ".5" }]]],
  // an arrow into a door: the way in for rescuers
  entry: ["safe", [stroke([["path", { d: "M9.2 2.2h4.3v11.6H9.2" }], ["path", { d: "M2 8h7.4" }], ["path", { d: "M6.6 5.1 9.5 8l-2.9 2.9" }]])]],
  // four arrows to the middle, where people gather
  assembly_point: ["safe", [stroke([["path", { d: "M2.4 2.4 5.6 5.6M13.6 2.4l-3.2 3.2M2.4 13.6l3.2-3.2M13.6 13.6l-3.2-3.2" }], ["path", { d: "M5.8 3.4v2.4H3.4M10.2 3.4v2.4h2.4M5.8 12.6v-2.4H3.4M10.2 12.6v-2.4h2.4" }]]), ["circle", { cx: "8", cy: "8", r: "1.6" }]]],
  // steps
  stairs: ["plain", [stroke([["path", { d: "M1.8 13.6h3.4v-3.4h3.4V6.8H12V3.4h2.2" }]])]],
  // up and down in a car
  elevator: ["plain", [["path", { d: "M4.9 6.9 8 3.2l3.1 3.7z" }], ["path", { d: "M4.9 9.1 8 12.8l3.1-3.7z" }]]],
  // a heart with a bolt: the defibrillator
  aed: ["safe", [["path", { "fill-rule": "evenodd", d: "M8 14.3S1.4 10.5 1.4 5.8A3.5 3.5 0 0 1 8 4.1a3.5 3.5 0 0 1 6.6 1.7C14.6 10.5 8 14.3 8 14.3zM8.9 4.9 6.1 9.1h2l-.8 3.5 3.1-4.6H8.3l.9-3.1z" }]]],
  // a drop of blood with a white cross: the Stop the bleed kit (tourniquet, gauze)
  bleeding_control_kit: ["red", [["path", { "fill-rule": "evenodd", d: "M8 1.2s-5 5.8-5 9.1a5 5 0 0 0 10 0c0-3.3-5-9.1-5-9.1zM7 7.5h2v2h2v2H9v2H7v-2H5v-2h2z" }]]],
  // the cross of first aid
  first_aid_kit: ["safe", [["path", { d: "M6.2 2.4h3.6v3.8h3.8v3.6H9.8v3.8H6.2V9.8H2.4V6.2h3.8z" }]]],
  // a person lying on a stretcher
  stretcher: ["safe", [["circle", { cx: "3.5", cy: "6.2", r: "1.6" }], ["rect", { x: "5.5", y: "5.1", width: "8.6", height: "2.4", rx: "1.1" }], stroke([["path", { d: "M1.6 9.8h12.8M3.6 9.8l-.7 2.9M12.4 9.8l.7 2.9" }]])]],
  // the extinguisher and its hose
  fire_extinguisher: ["red", [["rect", { x: "5.2", y: "5.2", width: "5.4", height: "9.4", rx: "1.7" }], ["rect", { x: "6.6", y: "2.6", width: "2.6", height: "2.2", rx: ".4" }], stroke([["path", { d: "M9.4 3.4h2.2l1.6 2.6" }]])]],
  // a bell
  fire_alarm: ["red", [["path", { d: "M8 1.8c.6 0 1 .4 1 1v.5a4.1 4.1 0 0 1 3.1 4v2.8l1.4 1.7v.9h-11v-.9l1.4-1.7V7.3a4.1 4.1 0 0 1 3.1-4v-.5c0-.6.4-1 1-1z" }], ["circle", { cx: "8", cy: "14.1", r: "1.3" }]]],
};
const PLAIN = [["rect", { x: "5", y: "5", width: "6", height: "6", rx: "1.5" }]];
const GROUP_TONE = { way: "safe", equipment: "safe" };

// "safe", "red" or "plain": the sign's colour (places.css: --place-safe, --place-red, --place-plain).
export function toneOf(kind, group) {
  const known = own(SIGNS, kind);
  return known ? known[0] : own(GROUP_TONE, group) || "plain";
}

// The <svg> of a kind, made with the DOM's calls (svg.js): no markup is parsed.
export function drawing(kind) {
  const known = own(SIGNS, kind);
  return svgElement("svg", { viewBox: "0 0 16 16", "aria-hidden": "true", focusable: "false", fill: "currentColor" }, known ? known[1] : PLAIN);
}

// <span class="place-sign place-sign--safe" data-kind="exit"><svg>…</svg></span>
export function sign(kind, group) {
  const square = document.createElement("span");
  square.className = "place-sign place-sign--" + toneOf(kind, group);
  square.dataset.kind = kind;
  square.append(drawing(kind));
  return square;
}
