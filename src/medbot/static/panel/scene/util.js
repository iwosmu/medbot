// Small things every part of the scene needs: the frame, the tokens, the bytes.

import { Color, SRGBColorSpace } from "three";

// A press and release within these is a click; anything longer or farther is a drag (CONTRACTS.md §6).
export const CLICK_PX = 5, CLICK_MS = 400;

// The map's frame is x right, y up the picture, z up from the floor. three's
// is y up: map (x, y, z) is three (x, z, -y). Every place the scene sets is
// written that way, where it is set.

// Heights above the floor, in metres, of what lies flat on it. Each a little
// over the one before, so none of them flickers against another.
export const LIFT = { footprint: 0.015, path: 0.03, goal: 0.035 };

// A token of tokens.css as [red, green, blue], 0 to 1, as the screen shows it.
// Through a canvas, so any way of writing a colour works, not only #RRGGBB.
const seen = new Map();
let ink = null;
export function rgbOf(name, fallback = "#888888") {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
  if (!seen.has(value)) {
    ink ??= Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
    ink.clearRect(0, 0, 1, 1);
    ink.fillStyle = fallback;
    ink.fillStyle = value; // a value the canvas does not know leaves the fallback
    ink.fillRect(0, 0, 1, 1);
    const [r, g, b] = ink.getImageData(0, 0, 1, 1).data;
    seen.set(value, [r / 255, g / 255, b / 255]);
  }
  return seen.get(value);
}

// A colour the scene works out from the tokens (derived), unless the look names it itself: the dark ops look
// sets --scene-* (ops.css), the light look sets none and keeps the worked-out tones.
export const rgbOr = (name, derived) => (getComputedStyle(document.documentElement).getPropertyValue(name).trim() ? rgbOf(name) : derived);

// The same as a three colour, for three's own materials.
export const colourOf = (name, fallback) => new Color().setRGB(...rgbOf(name, fallback), SRGBColorSpace);

// Between two colours: 0 gives a, 1 gives b.
export const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

// The bytes behind an address of `state.map` or `state.cloud`. Throws with a plain sentence.
export async function bytesAt(address, signal) {
  const r = await fetch(address, { signal });
  if (!r.ok) throw new Error(address + " answered " + r.status);
  return r.arrayBuffer();
}

// An angle as -pi to pi, for the short way from one angle to another.
const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));
export const turn = (from, to, t) => from + wrap(to - from) * t;
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
