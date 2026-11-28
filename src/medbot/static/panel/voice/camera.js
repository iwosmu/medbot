// Receive the station camera in the call card. The separate voice link owns both audio paths.
import { receiveVideo } from "./receiver.js";

export function createCamera(frame, note) {
  let receiver, retry, stopped = false;

  function watch() {
    if (stopped || receiver) return;
    try {
      receiver = receiveVideo("/voice/operator/watch", {
        onTrack(stream) {
          const video = document.createElement("video");
          video.autoplay = true;
          video.muted = true;
          video.playsInline = true;
          video.srcObject = stream;
          frame.querySelector("video")?.remove();
          frame.append(video);
          video.play().catch(() => {});
          frame.classList.add("is-playing");
        },
        onLost(message) {
          receiver = null;
          frame.querySelector("video")?.remove();
          frame.classList.remove("is-playing");
          note.textContent = message + " Trying again…";
          if (!stopped) retry = setTimeout(watch, 5000);
        },
      });
    } catch {
      note.textContent = "This browser could not open the camera.";
    }
  }

  addEventListener("pagehide", () => {
    stopped = true;
    clearTimeout(retry);
    receiver?.close();
  }, { once: true });
  watch();
}
