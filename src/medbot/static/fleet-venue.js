const $ = id => document.getElementById(id);
const coord = value => Number.isFinite(value) ? value.toFixed(5) : "—";
const hasCoordinates = context => Number.isFinite(context?.latitude) && Number.isFinite(context?.longitude);
const origins = {station_gps: "Station GPS fix", simulation_pin: "Simulated deployment pin", assigned_pin: "Assigned venue pin", manual_pin: "Manually entered coordinates"};

// The gateway publishes three-decimal station coordinates. Timestamp and accuracy
// readings may change on every poll while the usable public search pin stays put.
function stationQueryKey(context) {
  if (!hasCoordinates(context) || context.origin === "unknown" ||
      (context.origin === "station_gps" && (context.fix_stale || context.accuracy_m > 250))) return null;
  return [context.origin, Number(context.latitude.toFixed(3)), Number(context.longitude.toFixed(3))].join("/");
}

function parseDegree(text, limit) {
  const trimmed = text.trim();
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return Number.isFinite(value) && Math.abs(value) <= limit ? value : null;
}

export function describeLocation(context) {
  if (!hasCoordinates(context)) return (context?.fix_stale ? "The station GPS fix expired." : "Station GPS is unavailable.") + " Enter public coordinates to research this location.";
  const {origin, latitude, longitude, observed_at, age_s, accuracy_m} = context;
  const parts = [origins[origin] || "Unknown coordinate source", coord(latitude) + ", " + coord(longitude)];
  if (origin === "station_gps") {
    const at = Date.parse(observed_at);
    if (Number.isFinite(at)) parts.push("measured " + new Date(at).toLocaleString());
    if (Number.isFinite(age_s)) parts.push(Math.max(0, Math.round(age_s)) + " s old at last update");
    if (Number.isFinite(accuracy_m)) parts.push("reported accuracy " + Math.round(accuracy_m) + " m");
  } else if (origin === "assigned_pin") {
    parts.push(context.fix_stale ? "last station fix expired" : "no current station fix");
  } else if (origin === "simulation_pin") {
    parts.push("rehearsal location");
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
    default: return name ? "Place listed in this lookup · " + name + distance : "";
  }
}

export function mountVenueLocation(onSearch, showResults = () => {}) {
  let site = null, station = null, visible = false, lookup = null;
  const drafts = new Map();
  const manual = () => $("venue-mode").value === "manual_pin";
  function clearResults(message = "") {
    lookup?.abort();
    lookup = null;
    $("venue-consent").checked = false;
    showResults(null, message);
  }
  function entered() {
    const latitude = parseDegree($("venue-lat").value, 90), longitude = parseDegree($("venue-lon").value, 180);
    return latitude === null || longitude === null ? null : {latitude, longitude};
  }
  function paint() {
    const input = manual(), coords = input && entered();
    $("venue-inputs").hidden = !input;
    $("venue-reset").hidden = !input;
    let selected = stationQueryKey(station) ? station : null;
    let message = describeLocation(station);
    if (station?.origin === "station_gps" && !selected)
      message = station.fix_stale ? "The station GPS fix expired. Enter public coordinates."
        : "The station GPS fix is too imprecise for this lookup. Enter public coordinates.";
    if (input) {
      selected = coords;
      message = coords ? describeLocation({origin:"manual_pin", ...coords})
        : "Enter latitude from −90 to 90 and longitude from −180 to 180 in decimal degrees.";
    }
    $("venue-location").textContent = message;
    const valid = visible && !!site && hasCoordinates(selected);
    $("venue-consent").disabled = !valid || !!lookup;
    $("lookup").disabled = !valid || !!lookup || !$("venue-consent").checked;
  }
  function change() {
    clearResults();
    if (site) drafts.set(site.robot_id, {
      mode:$("venue-mode").value, latitude:$("venue-lat").value, longitude:$("venue-lon").value,
    });
    paint();
  }
  function setContext(context) {
    if (!manual() && stationQueryKey(context) !== stationQueryKey(station)) clearResults();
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
  function lookupCoordinates() {
    paint();
    if (manual()) return entered();
    return stationQueryKey(station) ? {} : null;
  }
  $("lookup").onclick = async () => {
    const payload = lookupCoordinates();
    if (!visible || !site || lookup || !payload || !$("venue-consent").checked) return;
    clearResults("Searching Tavily for the selected location…");
    const request = new AbortController();
    lookup = request;
    paint();
    try {
      const result = await onSearch(payload, request.signal, site.robot_id);
      if (lookup !== request) return;
      const count = result?.sources?.length || 0;
      showResults(result, count ? `Tavily returned ${count} public reference${count === 1 ? "" : "s"}.`
        : "No matching public references were found.");
    } catch (error) {
      if (lookup === request) showResults(null, error.message || "The live search failed.", true);
    } finally {
      if (lookup === request) {
        lookup = null;
        paint();
      }
    }
  };
  return {
    get busy() { return !!lookup; },
    setContext,
    lookupCoordinates,
    setVisible(next) {
      if (visible === next) return;
      visible = next;
      clearResults();
      paint();
    },
    setSite(next) {
      clearResults();
      site = next;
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
