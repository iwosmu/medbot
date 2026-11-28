// The robot's camera in the panel's card: the operator sees the person they talk with.
// A viewer's connection (WHEP) through medbot, at /voice/operator/watch. Picture only: the
// sound has its own two paths (link.js).

import { gathered } from "./link.js";

const RETRY_MS = 5000;

// `frame` gets the <video>, and the class "is-playing" while there is a picture; `note` says why there is none.
// `allowed()` false: no viewer is opened (the card shows the simulated view instead); stop() closes the one there is.
export function createCamera(frame, note, { allowed = () => true } = {}) {
  let pc = null, session = null, retryAt = 0;

  async function watch() {
    if (pc || Date.now() < retryAt || !allowed()) return;
    retryAt = Date.now() + RETRY_MS;
    const conn = new RTCPeerConnection();
    pc = conn;
    conn.addTransceiver("video", { direction: "recvonly" });
    conn.addEventListener("track", (e) => {
      // Made here, not in the HTML: Safari paints nothing in a <video> it did not see made in script.
      const video = document.createElement("video");
      video.autoplay = true; video.muted = true; video.playsInline = true;
      video.srcObject = e.streams[0];
      frame.querySelector("video")?.remove();
      frame.append(video); // over the grey placeholder
      video.play().catch(() => {});
      frame.classList.add("is-playing");
    });
    conn.addEventListener("connectionstatechange", () => {
      if (["failed", "closed", "disconnected"].includes(conn.connectionState) && pc === conn) stop("The picture is lost. Trying again…");
    });
    try {
      await conn.setLocalDescription(await conn.createOffer());
      await gathered(conn);
      const r = await fetch("/voice/operator/watch", { method: "POST", headers: { "Content-Type": "application/sdp" }, body: conn.localDescription.sdp });
      // Whatever MediaMTX answers when the camera gives nothing (404, 400), the operator reads the same plain line.
      if (r.status !== 201) throw new Error(r.status === 503 ? "The video server is not running" : "No picture from the camera");
      if (pc !== conn) { // stopped while MediaMTX answered: its session is let go at once
        const late = r.headers.get("Location");
        if (late) fetch(late, { method: "DELETE", keepalive: true }).catch(() => {});
        return;
      }
      session = r.headers.get("Location");
      await conn.setRemoteDescription({ type: "answer", sdp: await r.text() });
    } catch (e) {
      if (pc === conn) stop(`${e.message}. Trying again…`);
    }
  }

  function stop(message) {
    if (!pc) return;
    pc.close(); pc = null;
    if (session) fetch(session, { method: "DELETE", keepalive: true }).catch(() => {});
    session = null;
    frame.querySelector("video")?.remove();
    frame.classList.remove("is-playing");
    note.textContent = message;
  }

  addEventListener("pagehide", () => stop(""));
  setInterval(watch, 1000);
  watch();
  return { stop };
}
