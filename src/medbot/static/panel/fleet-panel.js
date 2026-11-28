// Fleet navigation is separate from the primary station's map and incident API.
import { emit } from "./state.js";
import { h } from "./menu/dom.js";

const params = new URLSearchParams(location.search);
export const primaryId = "cerber";
export const siteId = params.get("site") || primaryId;
export const offlineRoom = params.has("mock") && !params.has("site");
export const stationView = params.get("view") === "station";
export const fleetHref = "/?site=" + encodeURIComponent(siteId);
// The phone's voice and camera are attached to the primary station only.
export function canUseStationMedia(site) {
  return !!site && site.robot_id === primaryId && !site.simulated && verified && !switching;
}

export function watchStationGrant() {
  let timer, stopped = false;
  async function check() {
    try {
      const auth = await read("/api/auth/status");
      if (stopped) return;
      if (!auth.robot_ids?.includes(primaryId)) {
        location.replace(auth.authenticated ? fleetHref : "/login");
        return;
      }
    } catch {
      if (!stopped) location.replace(fleetHref);
      return;
    }
    timer = setTimeout(check, 3000);
  }
  timer = setTimeout(check, 3000);
  window.addEventListener("pageshow", (event) => { if (event.persisted) location.reload(); });
  window.addEventListener("pagehide", () => { stopped = true; clearTimeout(timer); }, {once: true});
}

let verified = false;
let switching = false;
let scanCaption = "";
let mapControl = false;

const select = h("select", { "aria-label": "Planning location", disabled: true });
const description = h("p", { class: "fleet-panel-note" });
const scope = h("a", { class: "link", href: fleetHref, text: "Verify or open robot controls ↗" });
const station = h("a", {
  class: "link",
  href: "/panel?site=cerber&view=station",
  text: "Open station twin ↗",
  hidden: true,
});

export function createFleetNav() {
  if (offlineRoom) return h("div");
  return h(
    "div",
    { class: "fleet-panel-nav" },
    h(
      "label",
      { class: "field" },
      h("span", { class: "field__name", text: "Planning location" }),
      select,
    ),
    description,
    scope,
    station,
  );
}

function reflect() {
  const page = document.documentElement;
  page.classList.toggle("fleet-scan-only", !!scanCaption);
  page.classList.toggle("fleet-map-walk", !!(scanCaption && mapControl && canMove()));
  page.classList.toggle("fleet-view-only", !canMove());
  if (scanCaption) {
    description.textContent = scanCaption;
  } else {
    description.textContent = verified
      ? "Station planning twin · robot access verified"
      : "Station planning twin · browsing";
  }
  station.hidden = mapControl || !(scanCaption && siteId === primaryId);
}

export function markScanOnly(caption) {
  scanCaption = caption;
  reflect();
}

export function canMove() {
  return !switching && (offlineRoom || (verified && (mapControl || (!scanCaption && siteId === primaryId))));
}

export function canEdit() {
  return !switching && (offlineRoom || (!scanCaption && siteId === primaryId));
}

async function read(path, options) {
  const response = await fetch(path, { cache: "no-store", ...options });
  if (response.status === 401) location.replace("/login");
  if (!response.ok) throw new Error("Fleet service answered " + response.status + ".");
  return response.json();
}

async function releaseOtherRobot(target, auth) {
  for (const id of new Set([...(auth.robot_ids || []), auth.pending_robot_id])) {
    if (id && id !== target && !auth.remembered_robot_ids?.includes(id)) {
      await read("/api/auth/robots/" + encodeURIComponent(id) + "/disconnect", { method: "POST" });
    }
  }
}

select.addEventListener("change", async () => {
  if (switching || !select.value || select.value === siteId) return;
  const next = select.value;
  switching = select.disabled = true;
  reflect();
  try {
    await releaseOtherRobot(next, await read("/api/auth/status"));
    location.assign("/panel?site=" + encodeURIComponent(next));
  } catch (error) {
    switching = select.disabled = false;
    select.value = siteId;
    reflect();
    emit("say", { text: "Could not switch locations. " + error.message, kind: "warn" });
  }
});

export async function openFleetSite() {
  if (offlineRoom) return null;
  const [fleet, auth] = await Promise.all([read("/api/fleet"), read("/api/auth/status")]);
  const site = fleet.sites.find((s) => s.robot_id === siteId);
  if (!site) throw new Error("Unknown fleet location. Open the fleet workspace to select a site.");
  await releaseOtherRobot(siteId, auth);
  verified = (auth.robot_ids || []).includes(siteId);
  mapControl = site.map_control;
  for (const s of fleet.sites)
    select.append(h("option", { value: s.robot_id, text: s.location + " · " + s.name }));
  select.value = siteId;
  select.disabled = false;
  document.title = site.name + " · " + site.location + " · MedBot";
  const heading = document.querySelector("#menu h1");
  if (heading) heading.textContent = site.name;
  reflect();
  return site;
}
