// A small way to make elements, for the menu's modules.
//
//   h("button", { class: "stop", type: "button", onclick: stop }, "Stop")
//
// `class` and `text` are what they say, a name that starts with "on" is a
// listener, anything else is an attribute (false and null leave it out).

export function h(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === false || value == null) continue;
    if (name === "class") node.className = value;
    else if (name === "text") node.textContent = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...kids.filter((kid) => kid != null && kid !== false));
  return node;
}

// Writes text only when it changed: the twin speaks 10 times a second, and
// a node that is written again is laid out again.
export function put(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

// True while the operator types: Space and the letters are theirs then.
export function typing(target) {
  return target instanceof HTMLElement
    && (target.isContentEditable || target.matches("textarea, select, input:not([type=checkbox], [type=radio], [type=button], [type=submit])"));
}
