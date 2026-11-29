import { openCameraReceiver } from "./camera-receiver.js";

const $ = (id) => document.getElementById(id);

export function mountFleetCamera(selectionChanged = () => {}) {
  let site = null, video = null, receiver = null;
  let frame = null, frameUrl = null, request = 0;
  const say = (text) => { $("camera-status").textContent = text; };
  const hasStationCamera = () => site?.robot_id === "cerber" && !site.simulated;
  function discard() {
    ++request;
    frame = null;
    if (frameUrl) URL.revokeObjectURL(frameUrl);
    frameUrl = null;
    $("selected-frame").removeAttribute("src");
    $("frame-selection").hidden = true;
    $("brief-consent").checked = false;
    selectionChanged();
  }
  function close() {
    receiver?.close();
    receiver = null;
    if (video) {
      video.pause();
      video.srcObject = null;
      video.load();
      video.remove();
      video = null;
    }
    $("camera-close").hidden = $("capture-frame").hidden = true;
    $("camera-dock").hidden = $("camera-open").hidden = !hasStationCamera();
    say("");
    discard();
  }
  $("camera-open").onclick = () => {
    if (!hasStationCamera()) return;
    close();
    video = document.createElement("video");
    video.autoplay = video.playsInline = video.muted = true;
    const current = video;
    video.addEventListener("loadeddata", () => {
      if (video !== current) return;
      $("capture-frame").hidden = false;
      say("Live");
    });
    video.addEventListener("error", () => {
      if (video !== current) return;
      close();
      say("This browser cannot play the video. Open the camera again.");
    });
    $("camera-screen").append(video);
    $("camera-open").hidden = true;
    $("camera-close").hidden = false;
    say("Connecting…");
    try {
      receiver = openCameraReceiver({
        onTrack(stream) {
          if (current !== video) return;
          current.srcObject = stream;
          current.play().catch(() => {});
        },
        onLost(message) { if (current === video) { close(); say(message); } },
      });
    } catch (e) { close(); say(e.message); }
  };
  $("capture-frame").onclick = async () => {
    if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
    const source = video;
    const sequence = ++request;
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1080 / Math.max(source.videoWidth, source.videoHeight));
    canvas.width = Math.max(1, Math.round(source.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(source.videoHeight * scale));
    const sourceLabel = "Station camera " + new Date().toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
    try {
      canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", .78));
      if (sequence !== request || video !== source) return;
      if (!blob || blob.size > 1_000_000) throw new Error("Frame is over 1 MB. Capture again.");
      discard();
      $("frame").value = "";
      frame = { blob, source: "station_camera", label: sourceLabel };
      frameUrl = URL.createObjectURL(blob);
      $("selected-frame").src = frameUrl;
      $("frame-origin").textContent = sourceLabel;
      $("frame-selection").hidden = false;
      selectionChanged();
    } catch (e) { if (sequence === request) say(e.message); }
  };
  $("camera-close").onclick = close;
  $("discard-frame").onclick = discard;
  $("frame").addEventListener("change", discard);
  window.addEventListener("pagehide", close);
  return {
    setSite(next) {
      if (next === site) return;
      site = next;
      close();
      $("frame").value = "";
      selectionChanged();
      $("frame").disabled = !site;
      $("frame-access").hidden = !!site;
    },
    selectedFrame: () => frame,
  };
}
