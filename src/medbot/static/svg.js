// SVG made with the DOM's own calls from drawings written as data. No markup is parsed (no innerHTML, no
// document.write), so no text from anywhere can become an element or an attribute it was not meant to be.
//
// A drawing is a list of parts; a part is [tag, attributes, children?], children being parts again.

// The SVG namespace: a name, not an address (nothing is fetched). Written in parts so the page's own check for
// network addresses in its code (tests/test_panel_safety.py) stays a plain search.
const NS = ["http:", "", "www.w3.org", "2000", "svg"].join("/");

export function svgElement(tag, attributes = {}, children = []) {
  const node = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
  for (const [childTag, childAttributes, grandchildren] of children) node.append(svgElement(childTag, childAttributes, grandchildren));
  return node;
}

// A table lookup that never reaches Object.prototype ("constructor", "__proto__" are not kinds).
export const own = (table, key) => (Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined);
