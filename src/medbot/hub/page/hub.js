// The /hub page: GET /hub/api/plugins (this laptop only), drawn as one card per plugin. No secret's value ever reaches it.
const STATE = { live: "live", stand_in: "stand-in", unavailable: "unavailable", not_wired: "not wired", failed: "failed", disabled: "disabled", not_started: "not started" };

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

function code(text) { return el("code", {}, text); }

function card(p) {
  const top = el("div", { class: "top" }, el("h2", {}, p.name), el("span", { class: "state " + p.state }, STATE[p.state] || p.state),
    el("span", { class: "meta" }, [p.builtin ? "built in" : p.package, p.version && "v" + p.version, p.issue && "#" + p.issue, p.owner].filter(Boolean).join(" · ")));
  const box = el("section", { class: "card" }, top);
  if (p.summary) box.append(el("p", { class: "reason" }, p.summary));
  if (p.reason) box.append(el("p", { class: "reason " + p.state }, p.reason));
  const rows = [
    ...p.tools.map((t) => [code(t.mcp), t.summary, t.scope ? code(t.scope) : "any token", t.robot ? "yes" : ""]),
    ...p.resources.map((r) => [code(r.uri), r.summary, r.scope ? code(r.scope) : "any token", r.robot ? "yes" : ""]),
    ...p.planned.map((name) => [code(name), "planned, not built", "", ""]),
  ];
  if (rows.length) {
    const head = el("thead", {}, el("tr", {}, el("th", {}, "Tool or resource"), el("th", {}, "What it does"), el("th", {}, "Scope"), el("th", {}, "This robot")));
    const body = el("tbody", {}, ...rows.map((r) => el("tr", {}, el("td", {}, r[0]), el("td", {}, r[1]), el("td", { class: "scope" }, r[2]), el("td", {}, r[3]))));
    box.append(el("table", {}, head, body));
  }
  if (p.secrets.length) box.append(el("p", { class: "meta" }, "Secrets it reads, by name: " + p.secrets.join(", ")));
  return box;
}

async function load() {
  const facts = document.getElementById("facts");
  try {
    const r = await fetch("/hub/api/plugins", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status + " " + r.statusText);
    const data = await r.json();
    const h = data.hub;
    facts.textContent = `Mission ${h.mission_id} · robot ${h.robot_id} · run ${h.run} · medbot ${h.software}`;
    document.getElementById("plugins").replaceChildren(...data.plugins.map(card));
  } catch (e) {
    facts.textContent = "Cannot read the plugins: " + e.message;
  }
}

load();
