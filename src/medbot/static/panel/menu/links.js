// Connections: what is connected now, and what is not (GET /api/links, src/medbot/links.py).
//
// A small picture of the site: the laptop on the left, one line to each part on the right, in
// groups (the robot, the phone, the internet). Each line has its state as a word and a mark, never
// as a colour alone, and its number beside it. Under the picture: what to do about the first link
// that is down. The server works out every state against its clock at the moment it answers; this
// file asks once a second and shows an answer only while it is fresh: with no answer for 2 s every
// line turns grey and says so. It never shows green from an old answer.
//
//   createLinks()                  the panel's card, in the menu (menu/index.js)
//   createLinks({ compact: true }) one line per link, for the drive page's header (static/drive-links.js)
//
// The look is in STYLE below, from the panel's tokens (tokens.css): the drive page loads the tokens
// but not panel.css.

import { h, put } from "./dom.js";
import { askOpen } from "./fold.js";
import { linksWords } from "./words.js";

const ASK_MS = 1000;
const FRESH_MS = 2000; // an answer older than this is not shown as true
const MOCK = new URLSearchParams(location.search).has("mock");
const GROUPS = [["robot", "Robot"], ["phone", "Phone"], ["internet", "Outside"]];

// One poller for the page, however many views show it: /api/links once a second.
const views = new Set();
let last = null, lastAt = 0, asking = false, started = false;

async function ask() {
  if (asking) return;
  asking = true;
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), FRESH_MS);
  try {
    const r = await fetch("/api/links", { signal: stop.signal, cache: "no-store" });
    if (r.ok) { last = await r.json(); lastAt = performance.now(); }
  } catch { /* no answer: the views show that after FRESH_MS */ }
  finally { clearTimeout(timer); asking = false; tick(); }
}

function tick() {
  const since = performance.now() - lastAt;
  for (const view of views) view(last, !last || since > FRESH_MS, since);
}

function watch(view) {
  views.add(view);
  if (started) return;
  started = true;
  lastAt = performance.now();
  ask();
  setInterval(ask, ASK_MS);
  setInterval(tick, 250);
}

// The same answers, for another part of the page: view(answer, old, since) up to four times a second.
// It joins the one poller above and asks for nothing more. The call card reads the camera's "source" here.
export function watchLinks(view) {
  if (!MOCK) watch(view);
}

const NO_ANSWER = "medbot does not answer: is it still running on this laptop?";

// "1 link up, 5 not set up", or the first problem: in the header's second line. A press opens the Links section.
const linksSummary = (answer) => linksWords(answer.links);

function showLinks() {
  const node = document.getElementById("links");
  if (!node) return;
  askOpen(node);
  node.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
}

export function createLinksBar() {
  installStyle();
  const mark = h("i", { class: "links__mark", "aria-hidden": "true" });
  const text = h("span", { class: "links__bartext", text: "Links: asking…" });
  const bar = h("button", { class: "links__bar", type: "button", title: "Show the links", onclick: showLinks }, mark, text);
  if (MOCK) { bar.hidden = true; return bar; }
  watch((answer, old, since) => {
    if (old) {
      bar.dataset.state = answer || since > FRESH_MS ? "down" : "unknown";
      put(text, answer || since > FRESH_MS ? "No answer from medbot" : "Links: asking…");
      return;
    }
    const f = answer.first;
    if (f) {
      const item = answer.links.find((i) => i.id === f.id);
      bar.dataset.state = f.state;
      put(text, f.name + ": " + item.word);
      return;
    }
    bar.dataset.state = answer.links.some((i) => i.state === "up") ? "up" : "unknown";
    put(text, linksSummary(answer));
  });
  return bar;
}

export function createLinks({ compact = false } = {}) {
  installStyle();
  const age = h("span", { class: "sec__aside links__age", text: "" });
  const todo = h("p", { class: "links__todo", role: "status" });
  const rows = new Map(); // id -> row
  const map = h("div", { class: "links__map" });
  const laptop = h("div", { class: "links__laptop", "aria-hidden": "true" }, h("span", { text: "Laptop" }));
  const lines = h("div", { class: "links__lines", role: "list", "aria-label": "Links from this laptop" });
  if (!compact) map.append(laptop);
  map.append(lines);
  const node = compact
    ? h("div", { class: "links links--compact", "aria-label": "Connections" }, lines, todo)
    : h("section", { class: "sec links", "aria-label": "Connections" },
        h("div", { class: "sec__head" }, h("h2", { text: "Links" }), age), map, todo);
  if (!compact) node.id = "links";

  if (MOCK) {
    lines.append(h("p", { class: "links__empty", text: "No connections in mock mode: there is no server here." }));
    return node;
  }

  function row(item) {
    let r = rows.get(item.id);
    if (r) return r;
    r = {
      mark: h("i", { class: "links__mark", "aria-hidden": "true" }),
      name: h("span", { class: "links__name", text: item.name }),
      word: h("span", { class: "links__word" }),
      num: h("span", { class: "links__num" }),
    };
    r.node = compact
      ? h("div", { class: "links__row", role: "listitem" }, r.mark, r.name, r.word)
      : h("div", { class: "links__row", role: "listitem" }, h("i", { class: "links__wire", "aria-hidden": "true" }),
          h("span", { class: "links__what" }, r.name, h("span", { class: "links__state" }, r.mark, r.word)), r.num);
    rows.set(item.id, r);
    return r;
  }

  function draw(answer, old) {
    const kids = [];
    for (const [end, label] of GROUPS) {
      const items = answer.links.filter((i) => i.end === end);
      if (!items.length) continue;
      if (!compact) kids.push(h("p", { class: "links__group", text: label }));
      for (const item of items) {
        const r = row(item);
        const state = old ? "unknown" : item.state;
        r.node.dataset.state = state;
        put(r.word, old ? "no answer from medbot" : item.word);
        put(r.num, old || !item.number ? "" : item.number);
        r.node.title = old ? "" : item.detail + (item.todo && item.state !== "up" ? " " + item.todo : "");
        kids.push(r.node);
      }
    }
    if (lines.children.length !== kids.length || kids.some((k, i) => lines.children[i] !== k)) lines.replaceChildren(...kids);
    const first = old ? { todo: NO_ANSWER, state: "down" } : answer.first;
    todo.hidden = !first;
    if (first) put(todo, (first.name ? first.name + ": " : "") + first.todo);
    todo.dataset.state = first ? first.state || (answer.links.find((i) => i.id === first.id) || {}).state || "down" : "";
  }

  watch((answer, old, since) => {
    if (answer) draw(answer, old);
    else if (since > FRESH_MS) { put(todo, NO_ANSWER); todo.hidden = false; todo.dataset.state = "down"; }
    put(age, !answer ? "asking…" : old ? "no answer for " + Math.round(since / 1000) + " s" : linksSummary(answer).replace(/ links? up/, " up"));
    node.classList.toggle("is-old", old);
  });
  return node;
}

let styled = false;
function installStyle() {
  if (styled) return;
  styled = true;
  document.head.append(h("style", { text: STYLE }));
}

// Five states, each with its own line and mark, so that none depends on colour alone:
//   up       a solid green line, a full dot
//   stale    a dashed amber line, a half dot
//   down     a dotted red line, a square
//   off      a thin grey line, an empty ring
//   unknown  a thin dashed grey line, a short dash
const STYLE = `
.links { font-variant-numeric: tabular-nums; }
.links__map { display: grid; grid-template-columns: 52px 1fr; column-gap: 0; }
.links__laptop {
  display: flex; align-items: center; justify-content: center;
  border: 1px solid var(--line); border-radius: var(--radius-s); background: var(--surface-2);
}
.links__laptop span { writing-mode: vertical-rl; rotate: 180deg; color: var(--text-2); font-size: 12px; font-weight: 600; letter-spacing: .02em; }
.links__lines { display: grid; gap: 2px; min-width: 0; }
.links__group { margin: 6px 0 0 34px; color: var(--text-3); font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .06em; }
.links__group:first-child { margin-top: 0; }
.links__row { display: grid; grid-template-columns: 28px minmax(0, 1fr) auto; align-items: center; column-gap: 6px; min-height: 36px; }
.links__wire { height: 0; border-top: 1px solid var(--line); }
.links__what { display: grid; min-width: 0; line-height: 1.25; }
.links__name { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.links__state { display: flex; align-items: baseline; gap: 5px; min-width: 0; font-size: 12px; line-height: 1.3; color: var(--text-2); }
.links__state .links__mark { translate: 0 -1px; }
.links__word { min-width: 0; }
.links__num { color: var(--text-2); font-size: 12px; text-align: right; white-space: nowrap; }
.links__mark { flex: none; width: 8px; height: 8px; border-radius: 50%; box-sizing: border-box; border: 1.5px solid var(--text-3); }

.links__row[data-state="up"] .links__wire { border-top: 2px solid var(--accent); }
.links__row[data-state="up"] .links__mark { border-color: var(--accent); background: var(--accent); }
.links__row[data-state="up"] .links__word { color: var(--accent-strong); }
.links__row[data-state="stale"] .links__wire { border-top: 2px dashed var(--warn); }
.links__row[data-state="stale"] .links__mark { border-color: var(--warn); background: linear-gradient(90deg, var(--warn) 50%, transparent 50%); }
.links__row[data-state="stale"] .links__word { color: var(--text); }
.links__row[data-state="down"] .links__wire { border-top: 2px dotted var(--bad); }
.links__row[data-state="down"] .links__mark { border-color: var(--bad); background: var(--bad); border-radius: 2px; }
.links__row[data-state="down"] .links__word { color: var(--bad-strong); font-weight: 600; }
.links__row[data-state="unknown"] .links__wire { border-top: 1px dashed var(--text-3); }
.links__row[data-state="unknown"] .links__mark { height: 2px; border: 0; border-radius: 1px; background: var(--text-3); }

.links__todo { margin-top: var(--space-3); color: var(--text-2); font-size: 12px; line-height: 1.45; }
.links__todo[data-state="down"], .links__todo[data-state="stale"] { position: relative; padding-left: 14px; color: var(--text); }
.links__todo[data-state="down"]::before, .links__todo[data-state="stale"]::before { content: ""; position: absolute; left: 0; top: .45em; width: 7px; height: 7px; box-sizing: border-box; }
.links__todo[data-state="down"]::before { border-radius: 2px; background: var(--bad); }
.links__todo[data-state="stale"]::before { border-radius: 50%; border: 1.5px solid var(--warn); background: linear-gradient(90deg, var(--warn) 50%, transparent 50%); }
.links__empty { color: var(--text-2); font-size: 12px; line-height: 1.45; }
.links.is-old .links__laptop { border-style: dashed; }

/* The links in the header's second line (menu/cerber.js): quiet text that opens the Links section. */
.links__bar {
  display: inline-flex; align-items: center; gap: 6px; min-width: 0; padding: 0; border: 0; background: none;
  color: inherit; font: inherit; text-align: left; cursor: pointer;
}
.links__bar:hover .links__bartext { color: var(--text); text-decoration: underline; text-underline-offset: 3px; }
.links__bar:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.links__bartext { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.links__bar .links__mark { width: 6px; height: 6px; }
.links__bar[data-state="up"] .links__mark { border-color: var(--accent); background: var(--accent); }
.links__bar[data-state="stale"] .links__mark { border-color: var(--warn); background: linear-gradient(90deg, var(--warn) 50%, transparent 50%); }
.links__bar[data-state="down"] .links__mark { border-color: var(--bad); background: var(--bad); border-radius: 1px; }
.links__bar[data-state="down"] .links__bartext { color: var(--bad-strong); font-weight: 600; }
.links__bar[data-state="unknown"] .links__mark { height: 2px; border: 0; border-radius: 1px; background: var(--text-3); }

/* The drive page's header: one line per link, no picture. */
.links--compact { margin-top: var(--space-3); }
.links--compact .links__lines { display: flex; flex-wrap: wrap; gap: 4px 12px; }
.links--compact .links__row { display: inline-flex; align-items: center; gap: 5px; min-height: 0; font-size: 12px; }
.links--compact .links__name { font-size: 12px; font-weight: 500; color: var(--text); }
.links--compact .links__word { font-size: 12px; color: var(--text-2); }
.links--compact .links__todo { margin-top: 6px; }
`;
