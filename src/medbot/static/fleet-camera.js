import { openCameraReceiver } from "./camera-receiver.js";

const $ = (id) => document.getElementById(id);

export function mountFleetCamera(selectionChanged = () => {}) {
  let site = null, video = null, recordingUrl = null, receiver = null;
  let frame = null, frameUrl = null, request = 0;
  const say = (text) => { $("camera-status").textContent = text; };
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
      video.removeAttribute("src");
      video.load();
      video.remove();
      video = null;
    }
    if (recordingUrl) URL.revokeObjectURL(recordingUrl);
    recordingUrl = null;
    $("camera-recording").value = "";
    $("camera-close").hidden = $("capture-frame").hidden = true;
    $("camera-open").hidden = !site || site.simulated;
    $("camera-file").hidden = !site;
    say("");
    discard();
  }
  function openVideo(isRecording) {
    close();
    video = document.createElement("video");
    video.autoplay = video.playsInline = video.muted = true;
    video.controls = isRecording;
    const current = video;
    video.addEventListener("loadeddata", () => {
      if (video !== current) return;
      $("capture-frame").hidden = false;
      say(isRecording ? "Local recording" : "Live station camera");
    });
    video.addEventListener("error", () => {
      if (video !== current) return;
      close();
      say("The browser could not play this video.");
    });
    $("camera-screen").append(video);
    $("camera-open").hidden = $("camera-file").hidden = true;
    $("camera-close").textContent = isRecording ? "Close recording" : "Close camera";
    $("camera-close").hidden = false;
    return video;
  }
  $("camera-open").onclick = () => {
    if (!site || site.simulated || site.robot_id !== "cerber") return;
    const current = openVideo(false);
    say("Connecting to the station camera…");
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
  $("camera-file").onclick = () => { if (site) $("camera-recording").click(); };
  $("camera-recording").onchange = () => {
    const file = $("camera-recording").files[0];
    if (!site || !file) return;
    const current = openVideo(true);
    recordingUrl = URL.createObjectURL(file);
    current.src = recordingUrl;
    say("Loading local recording…");
  };
  $("capture-frame").onclick = async () => {
    if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
    const source = video;
    const sequence = ++request;
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1080 / Math.max(source.videoWidth, source.videoHeight));
    canvas.width = Math.max(1, Math.round(source.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(source.videoHeight * scale));
    const sourceLabel = recordingUrl ? "Local recording at " + source.currentTime.toFixed(1) + " s"
      : "Station camera · " + new Date().toISOString();
    try {
      canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", .78));
      if (sequence !== request || video !== source) return;
      if (!blob || blob.size > 1_000_000) throw new Error("Select a smaller frame.");
      discard();
      $("frame").value = "";
      frame = { blob, source: recordingUrl ? "local_recording" : "station_camera", label: sourceLabel };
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
      $("camera-dock").hidden = !site;
    },
    selectedFrame: () => frame,
  };
}
