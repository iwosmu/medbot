const key = location.hash.slice(1);
history.replaceState(null, "", "/");
const button = document.getElementById("share");
const status = document.getElementById("status");
if (!key || !navigator.geolocation) {
  button.disabled = true;
  status.textContent = "Open the link from the station terminal in a browser with location access.";
}
button.addEventListener("click", () => {
  button.disabled = true;
  status.textContent = "Waiting for this station’s location…";
  navigator.geolocation.getCurrentPosition(async position => {
    const {latitude, longitude, accuracy} = position.coords;
    try {
      if (!Number.isFinite(accuracy) || accuracy > 250) throw new Error("Location accuracy exceeds 250 m. Try again for a closer fix.");
      const result = await fetch("/fix", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Station-Request": key},
        body: JSON.stringify({latitude, longitude, accuracy_m: accuracy, measured_at: new Date(position.timestamp).toISOString()}),
      });
      if (!result.ok) throw new Error((await result.json()).detail);
      status.textContent = "Station fix accepted. In Venue research, select Station fix or deployment pin.";
    } catch (err) {
      status.textContent = err.message || "The station gateway did not accept this sample.";
      button.disabled = false;
    }
  }, error => {
    status.textContent = error.message || "The browser could not get a location.";
    button.disabled = false;
  }, {enableHighAccuracy: true, maximumAge: 0, timeout: 20000});
});
