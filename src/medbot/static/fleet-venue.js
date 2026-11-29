const $ = id => document.getElementById(id);
const coord = value => Number.isFinite(value) ? value.toFixed(5) : "—";
const hasCoordinates = context => Number.isFinite(context?.latitude) && Number.isFinite(context?.longitude);
const origins = {station_gps: "Station GPS fix", assigned_pin: "Assigned venue pin", manual_pin: "Manually entered coordinates"};

function parseDegree(text, limit) {
  const trimmed = text.trim();
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return Number.isFinite(value) && Math.abs(value) <= limit ? value : null;
}

export function describeLocation(context) {
  if (!hasCoordinates(context)) return "Station GPS is unavailable. Choose Enter public coordinates to research a location.";
  const {origin, latitude, longitude, observed_at, age_s, accuracy_m} = context;
  const parts = [origins[origin] || "Unknown coordinate source", coord(latitude) + ", " + coord(longitude)];
  if (origin === "station_gps") {
    const at = Date.parse(observed_at);
    if (Number.isFinite(at)) parts.push("measured " + new Date(at).toLocaleString());
    if (Number.isFinite(age_s)) parts.push(Math.max(0, Math.round(age_s)) + " s old at last update");
    if (Number.isFinite(accuracy_m)) parts.push("reported accuracy " + Math.round(accuracy_m) + " m");
  } else if (origin === "assigned_pin") {
    parts.push(context.fix_stale ? "last station fix expired" : "no current station fix");
  }
  return parts.join(" · ");
}

export function describeMatch(context) {
  if (!context) return "";
  const name = [context.venue, context.city, context.country].filter(Boolean).join(", ");
  const distance = Number.isFinite(context.distance_m) ? " (" + Math.round(context.distance_m) + " m from the pin)" : "";
  switch (context.method) {
    case "public_venue_pin": return "Matches the published coordinates for " + name + distance + ". Confirm the robot’s position on site.";
    case "nearby_landmark": return "Nearby landmark · " + name + distance + ". The building at the pin is unconfirmed.";
    case "ambiguous": return "Several places match this area. The building at the pin remains unconfirmed.";
    case "unresolved": return "The public lookup could not identify a venue at these coordinates.";
    case "lookup_unavailable": return "The place lookup was unavailable. The venue at these coordinates remains unknown.";
    default: return name ? "Place listed in the saved research · " + name + distance : "";
  }
}

export function mountVenueLocation(onSearch) {
  let site = null, station = null, busy = false, generation = 0;
  const drafts = new Map();
  const manual = () => $("venue-mode").value === "manual_pin";
  function entered() {
    const latitude = parseDegree($("venue-lat").value, 90), longitude = parseDegree($("venue-lon").value, 180);
    return latitude === null || longitude === null ? null : {latitude, longitude};
  }
  function paint() {
    const input = manual(), coords = input && entered();
    $("venue-inputs").hidden = !input;
    $("venue-reset").hidden = !input;
    $("venue-location").textContent = input
      ? coords ? describeLocation({origin:"manual_pin", ...coords}) : "Enter latitude from −90 to 90 and longitude from −180 to 180 in decimal degrees."
      : describeLocation(station);
    const valid = !!site && (input ? !!coords : hasCoordinates(station));
    $("venue-consent").disabled = !valid || busy;
    $("lookup").disabled = !valid || busy || !$("venue-consent").checked;
    for (const id of ["venue-mode", "venue-lat", "venue-lon", "venue-reset"]) $(id).disabled = busy;
  }
  function change() {
    $("venue-consent").checked = false;
    if (site) drafts.set(site.robot_id, {
      mode:$("venue-mode").value, latitude:$("venue-lat").value, longitude:$("venue-lon").value,
    });
    paint();
  }
  function setContext(context) {
    if (!context) return;
    if (!manual() && (context.origin !== station?.origin || coord(context.latitude) !== coord(station?.latitude)
      || coord(context.longitude) !== coord(station?.longitude))) $("venue-consent").checked = false;
    station = context;
    paint();
  }
  $("venue-mode").onchange = change;
  $("venue-lat").oninput = $("venue-lon").oninput = change;
  $("venue-consent").onchange = paint;
  $("venue-reset").onclick = () => {
    $("venue-mode").value = "default";
    $("venue-lat").value = $("venue-lon").value = "";
    change();
  };
  $("lookup").onclick = async () => {
    const payload = manual() ? entered() : hasCoordinates(station) ? {} : null;
    if (!site || busy || !payload || !$("venue-consent").checked) return;
    const requestedGeneration = generation;
    busy = true;
    $("venue-consent").checked = false;
    paint();
    try { await onSearch(payload); }
    finally {
      if (generation === requestedGeneration) {
        busy = false;
        paint();
      }
    }
  };
  return {
    get busy() { return busy; },
    setContext,
    setSite(next) {
      ++generation;
      site = next;
      busy = false;
      const draft = next && drafts.get(next.robot_id);
      $("venue-mode").value = draft?.mode || "default";
      $("venue-lat").value = draft?.latitude || "";
      $("venue-lon").value = draft?.longitude || "";
      $("venue-consent").checked = false;
      station = next?.location_context || (next && {origin:"assigned_pin", latitude:next.latitude, longitude:next.longitude});
      paint();
    },
  };
}
