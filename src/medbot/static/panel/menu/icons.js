// The incident types as small pictures, drawn here: no icon font,
// nothing from the network. Each is a white glyph for a disc in the type's
// colour, on a 16 x 16 grid. The same drawing serves the menu (inline SVG)
// and the pins in the scene (a CSS mask, see installIcons).

import { own, svgElement } from "../../svg.js";

// type: the drawing on a 16 x 16 grid (svg.js)
const SHAPES = {
  // a flame
  fire: [["path", { d: "M8.4 1.8c.3 2.3 3.4 4 3.4 7.9a3.8 3.8 0 0 1-7.6.2c0-1.5.6-2.6 1.5-3.5.1 1 .6 1.7 1.3 1.9-.5-2.2.1-4.8 1.4-6.5z" }]],
  // the cross of first aid
  casualty: [["path", { d: "M6.3 2.5h3.4v3.8h3.8v3.4H9.7v3.8H6.3V9.7H2.5V6.3h3.8z" }]],
  // a warning triangle, the mark cut out of it
  hazard: [["path", { "fill-rule": "evenodd", d: "M8 1.9c.4 0 .8.2 1 .6l5.3 9.4c.4.8-.1 1.7-1 1.7H2.7c-.9 0-1.4-.9-1-1.7L7 2.5c.2-.4.6-.6 1-.6zm-.8 4v3.9h1.6V5.9zm0 5.1v1.5h1.6V11z" }]],
  // the bar of a no-entry sign
  blocked: [["rect", { x: "2.8", y: "6.3", width: "10.4", height: "3.4", rx: "1" }]],
  // radio waves over a point
  access_point: [["g", { fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round" }, [["path", { d: "M2.7 6.8a7.6 7.6 0 0 1 10.6 0" }], ["path", { d: "M5.1 9.3a4.2 4.2 0 0 1 5.8 0" }]]], ["circle", { cx: "8", cy: "12", r: "1.3" }]],
  // lines of writing
  note: [["g", { fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round" }, [["path", { d: "M4 5h8M4 8h8M4 11h4.5" }]]]],
  // a person, head and shoulders: a made-up one the simulated search looks for
  sim_person: [["circle", { cx: "8", cy: "5.2", r: "2.5" }], ["path", { d: "M3.4 13.4c0-2.9 2-4.6 4.6-4.6s4.6 1.7 4.6 4.6z" }]],
};
// A type the server knows and this file does not yet: a plain point.
const UNKNOWN = [["circle", { cx: "8", cy: "8", r: "2.6" }]];

// In class and token names the type's "_" is "-" (CONTRACTS.md §7.12).
export const slug = (type) => String(type).replace(/_/g, "-");

function drawing(type) {
  // Made with the DOM's calls (svg.js): no markup is parsed, whatever the type says.
  return svgElement("svg", { viewBox: "0 0 16 16", "aria-hidden": "true", focusable: "false" }, own(SHAPES, type) || UNKNOWN);
}

// <span class="glyph glyph--fire"><svg>…</svg></span>: the disc and its glyph.
export function icon(type) {
  const disc = document.createElement("span");
  disc.className = "glyph glyph--" + slug(type);
  disc.append(drawing(type));
  return disc;
}

// The pins are the scene's elements, with an empty <i> for the dot. So the
// glyph gets there as a mask: --icon-fire and the others, set on the page's
// root, which panel.css reads. One drawing, two places.
export function installIcons() {
  const write = new XMLSerializer();
  for (const type of Object.keys(SHAPES)) {
    const picture = "data:image/svg+xml," + encodeURIComponent(write.serializeToString(drawing(type)));
    document.documentElement.style.setProperty("--icon-" + slug(type), 'url("' + picture + '")');
  }
}
