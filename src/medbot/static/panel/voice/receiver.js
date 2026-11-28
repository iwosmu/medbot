// Shared, receive-only camera connection for the station card, drive page and fleet workspace.
export function gathered(connection) {
  if (connection.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(done, 2000);
    function changed() {
      if (connection.iceGatheringState === "complete") done();
    }
    function done() {
      clearTimeout(timer);
      connection.removeEventListener("icegatheringstatechange", changed);
      resolve();
    }
    connection.addEventListener("icegatheringstatechange", changed);
  });
}

export function receiveVideo(endpoint, { onTrack, onLost }) {
  const connection = new RTCPeerConnection();
  let closed = false, session = null;
  function releaseSession() {
    if (!session) return;
    const path = session;
    session = null;
    void fetch(path, { method: "DELETE", credentials: "same-origin", keepalive: true }).catch(() => {});
  }
  function close() {
    if (!closed) {
      closed = true;
      connection.close();
    }
    releaseSession();
  }
  function lost(message) {
    if (closed) return;
    close();
    onLost(message);
  }
  connection.addTransceiver("video", { direction: "recvonly" });
  connection.addEventListener("track", ({ streams, track }) => {
    if (!closed && track.kind === "video") onTrack(streams[0] || new MediaStream([track]));
  });
  connection.addEventListener("connectionstatechange", () => {
    if (["failed", "closed", "disconnected"].includes(connection.connectionState)) lost("Camera disconnected.");
  });
  async function negotiate() {
    await connection.setLocalDescription(await connection.createOffer());
    await gathered(connection);
    if (closed) return;
    const response = await fetch(endpoint, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/sdp" }, body: connection.localDescription.sdp,
    });
    if (response.status !== 201)
      throw new Error([401, 403].includes(response.status) ? "Verify this robot to open its camera."
        : [404, 503].includes(response.status) ? "Station camera unavailable."
        : "Camera gateway returned " + response.status + ".");
    const path = response.headers.get("Location");
    const prefix = endpoint + "/";
    if (!path?.startsWith(prefix) || !/^[A-Za-z0-9-]{1,64}$/.test(path.slice(prefix.length)))
      throw new Error("Invalid camera session.");
    session = path;
    if (closed) return releaseSession();
    await connection.setRemoteDescription({ type: "answer", sdp: await response.text() });
  }
  negotiate().catch((error) => lost(error.message));
  return { connection, close };
}
