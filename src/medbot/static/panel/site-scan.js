import { state, emit } from "./state.js";

// The two corridor positions are measured map coordinates from docs/autonomy.md.
const referenceViews = {
  overview: { name: "Building overview" },
  "east-corridor": { name: "East corridor", camera: { x: 10, y: 5.2, azimuth: 0.9, polar: 0.84, distance: 16 } },
  "south-corridor": { name: "South corridor", camera: { x: 4.6, y: -7, azimuth: -1.9, polar: 0.79, distance: 15 } },
};

export async function readSiteScan(id, signal) {
  const response = await fetch("/api/fleet/" + encodeURIComponent(id) + "/scan", { cache: "no-store", signal });
  if (response.status === 401) location.replace("/login");
  if (!response.ok) throw new Error("Could not load the scan (" + response.status + ").");
  return response.json();
}

export function displaySiteScan(scene, bundle, signal) {
  const releaseScan = bundle?.reference && bundle.cloud?.source === "Untitled_Scan_13_19_42.ply";
  const view = releaseScan ? referenceViews[scene] : null;
  const map = bundle?.map ? {
    ...bundle.map,
    scanAssets: { model: bundle.model, mesh: bundle.mesh },
    startView: view?.camera,
    signal,
  } : null;
  state.scanMessage = bundle ? "No scan is installed for this location." : "Loading scan…";
  state.map = map;
  // Fleet planning uses the processed floor, walls and objects. The point file can be many MB.
  state.cloud = null;
  emit("map", map);
  emit("cloud", state.cloud);
  let caption = map ? "Site-specific map" : state.scanMessage;
  if (bundle?.reference) caption = releaseScan ? "Shared training scan · iPhone LiDAR" : "Shared training map";
  return {
    title: view?.name ?? (map ? "Map overview" : "No scan"),
    caption,
  };
}
