// Read the native station layers for the hub without starting the operator panel's control connections.
import { state, emit } from "./panel/state.js";

export async function sceneData(path, signal) {
  const response = await fetch(path, { cache: "no-store", signal });
  if (response.status === 401) location.replace("/login");
  if (!response.ok) throw new Error("Map data unavailable (" + response.status + ").");
  return response.json();
}

function show(key, value) {
  state[key] = value;
  emit(key, value);
}

export function showPose(twin) {
  show("twin", twin);
  show("path", twin?.path ?? null);
}

function showAnnotations(areas, catalog) {
  if (areas) {
    if (!areas.some((area) => area.id === state.areaSelected)) show("areaSelected", null);
    show("areas", areas);
    if (state.layers.areas !== Boolean(areas.length)) show("layers", { ...state.layers, areas: Boolean(areas.length) });
  }
  if (catalog) {
    if (!catalog.places.some((place) => place.id === state.placeSelected)) show("placeSelected", null);
    show("placeKinds", catalog.kinds ?? []);
    show("places", catalog.places);
  }
}

function mapDescription(map, partial) {
  return {
    title: map ? "Station planning scene" : "No station map",
    caption: !map ? state.scanMessage : [
      map.display_name || map.name,
      state.areas.length ? state.areas.length + " rooms and zones" : "",
      partial ? "Some map layers are unavailable" : "",
    ].filter(Boolean).join(" · "),
  };
}

export function clearStationLayers() {
  show("planFloor", null);
  showAnnotations([], { places: [] });
  showPose(null);
}

// Place edits in the operator panel can leave the geometry revision unchanged.
export async function refreshStationAnnotations(map, signal) {
  const [rooms, places] = await Promise.allSettled([
    sceneData("/api/areas", signal), sceneData("/api/places", signal),
  ]);
  if (signal.aborted || state.map !== map) return;
  showAnnotations(rooms.value?.areas, places.value);
  return mapDescription(map, rooms.status === "rejected" || places.status === "rejected");
}

export async function displayStationMap(map, signal) {
  const parts = map ? await Promise.allSettled([
    sceneData("/api/map/cloud", signal),
    sceneData("/api/map/plan-floor", signal),
    sceneData("/api/areas", signal),
    sceneData("/api/places", signal),
  ]) : [];
  if (signal.aborted) return;
  const [cloud, plan, rooms, places] = parts.map((part) => part.value);
  state.scanMessage = "The station has no planning map loaded.";
  show("map", map && { ...map, walkable: "/api/twin/walkable", signal });
  show("cloud", cloud?.cloud ? { ...cloud.cloud, signal } : null);
  show("planFloor", plan?.plan_floor ?? null);
  show("layers", { ...state.layers, planFloor: !!plan?.plan_floor });
  showAnnotations(rooms?.areas ?? [], places ?? { places: [] });
  return mapDescription(map, parts.some((part) => part.status === "rejected"));
}
