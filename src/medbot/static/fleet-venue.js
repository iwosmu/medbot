const $ = id => document.getElementById(id);
const coord = value => Number.isFinite(value) ? value.toFixed(5) : "—";
const hasCoordinates = context => Number.isFinite(context?.latitude) && Number.isFinite(context?.longitude);
const origins = {station_gps: "Station GPS fix", simulation_pin: "Simulated deployment pin", assigned_pin: "Assigned venue pin", manual_pin: "Manually entered coordinates", device_gps: "Operator device location"};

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
  if (!hasCoordinates(context)) return (context?.fix_stale ? "The station GPS fix expired." : "Station GPS is unavailable.") + " If you are on site, use this device’s location or enter public coordinates.";
  const {origin, latitude, longitude, observed_at, age_s, accuracy_m} = context;
  const parts = [origins[origin] || "Unknown coordinate source", coord(latitude) + ", " + coord(longitude)];
  if (origin === "station_gps" || origin === "device_gps") {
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
  const device = () => $("venue-mode").value === "device_gps";
  let deviceFix = null, deviceMessage = "", deviceRequest = 0, deviceExpiry;
  function clearResults(message = "") {
    lookup?.abort();
    lookup = null;
    $("venue-consent").checked = false;
    showResults(null, message);
  }
  function forgetDeviceFix() {
    clearTimeout(deviceExpiry);
    deviceFix = null;
    deviceMessage = "";
    ++deviceRequest;
  }
  function entered() {
    const latitude = parseDegree($("venue-lat").value, 90), longitude = parseDegree($("venue-lon").value, 180);
    return latitude === null || longitude === null ? null : {latitude, longitude};
  }
  function paint() {
    const input = manual(), coords = input && entered();
    $("venue-inputs").hidden = !input;
    $("venue-device").hidden = !device();
    $("venue-device").disabled = !visible;
    $("venue-reset").hidden = !input && !device();
    if (deviceFix && Date.now() - deviceFix.observed_ms >= 120000) {
      forgetDeviceFix();
      deviceMessage = "This fix expired. Request a fresh device location.";
      clearResults();
    }
    let selected = stationQueryKey(station) ? station : null;
    let message = describeLocation(station);
    if (station?.origin === "station_gps" && !selected)
      message = station.fix_stale ? "The station GPS fix expired. Select another location."
        : "The station GPS fix is too imprecise for this lookup. Select a public pin or a device on site.";
    if (input) {
      selected = coords;
      message = coords ? describeLocation({origin:"manual_pin", ...coords})
        : "Enter latitude from −90 to 90 and longitude from −180 to 180 in decimal degrees.";
    } else if (device()) {
      selected = deviceFix;
      message = deviceFix ? describeLocation({...deviceFix, observed_at: new Date(deviceFix.observed_ms).toISOString()})
        : deviceMessage || "Choose this option only when this device is at the mission site.";
    }
    $("venue-location").textContent = message;
    const valid = visible && !!site && hasCoordinates(selected);
    $("venue-consent").disabled = !valid || !!lookup;
    $("lookup").disabled = !valid || !!lookup || !$("venue-consent").checked;
  }
  function change() {
    forgetDeviceFix();
    clearResults();
    if (site) drafts.set(site.robot_id, {
      mode:$("venue-mode").value, latitude:$("venue-lat").value, longitude:$("venue-lon").value,
    });
    paint();
  }
  function setContext(context) {
    if (!manual() && !device() && stationQueryKey(context) !== stationQueryKey(station)) clearResults();
    station = context;
    paint();
  }
  $("venue-mode").onchange = change;
  $("venue-lat").oninput = $("venue-lon").oninput = change;
  $("venue-consent").onchange = paint;
  $("venue-device").onclick = () => {
    if (!visible || !device()) return;
    forgetDeviceFix();
    clearResults();
    const geo = globalThis.navigator?.geolocation;
    const request = deviceRequest;
    deviceMessage = geo ? "Waiting for device location…" : "Device location is unavailable. Use HTTPS or localhost, or enter public coordinates.";
    paint();
    if (!geo) return;
    geo.getCurrentPosition(position => {
      if (request !== deviceRequest) return;
      const {latitude, longitude, accuracy} = position.coords;
      if (Number.isFinite(accuracy) && accuracy >= 0 && accuracy <= 250) {
        deviceFix = {origin:"device_gps", latitude, longitude, accuracy_m:accuracy, observed_ms:Math.round(position.timestamp)};
        deviceExpiry = setTimeout(paint, Math.max(0, deviceFix.observed_ms + 120000 - Date.now()));
      } else deviceMessage = "The fix is too imprecise to identify a venue. Retry or enter public coordinates.";
      paint();
    }, error => {
      if (request !== deviceRequest) return;
      deviceMessage = error.code === 1 ? "Location permission was denied. Allow access in your browser or enter public coordinates."
        : "The device could not get a location. Retry or enter public coordinates.";
      paint();
    }, {enableHighAccuracy:true, maximumAge:0, timeout:12000});
  };
  $("venue-reset").onclick = () => {
    $("venue-mode").value = "default";
    $("venue-lat").value = $("venue-lon").value = "";
    change();
  };
  function lookupCoordinates() {
    paint();
    return manual() ? entered() : device() ? deviceFix : stationQueryKey(station) ? {} : null;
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
      ++deviceRequest;
      deviceMessage = "";
      clearResults();
      paint();
    },
    setSite(next) {
      forgetDeviceFix();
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
