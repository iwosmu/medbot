// The voice link itself (issue #6): the connections and who is heard when. No page is built here.
//
// An end has two WebRTC connections through medbot to MediaMTX: one to listen (WHEP) and one to
// talk (WHIP). Either can be down while the other works, and each is tried again by itself.
// A third one, "robot", listens to the robot's own voice (src/medbot/voice/robot.py): the phone
// plays it beside the operator's whenever there is one, and the operator's page while the robot talks.
//
//   "operator"  the panel's card: hears the phone's microphone, talks into the phone's speaker
//   "phone"     /voice/phone: a stand-in for the phone on the robot, in a tab of this laptop
//
// The operator's microphone is sent only while Talk is held, and what comes from the phone is
// silent for that time: the phone's microphone hears its own speaker, and the operator would hear
// their own voice come back. With the microphone kept open both directions are open at once; that
// needs headphones here and an echo canceller on the phone.

const RETRY_MS = 3000;
const STALL_MS = 2500; // sound that is "on" but brings, or takes, no packet for this long is dead: ask for it again
const TAIL_MS = 300;   // after Talk is let go, the phone's sound stays silent this long: the end of the echo

export function gathered(conn) {
  if (conn.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((done) => {
    conn.addEventListener("icegatheringstatechange", () => conn.iceGatheringState === "complete" && done());
    setTimeout(done, 2000);
  });
}

// `changed()` is called whenever something the page shows may be different; `said(text)` with a
// sentence for the person when the microphone cannot be had ("" takes it back).
export function createLink(end, { changed = () => {}, said = () => {} } = {}) {
  const operator = end === "operator";
  const other = operator ? "the phone" : "the operator";
  let on = false;
  let open = false;     // the operator keeps the microphone open
  let mic = null;       // MediaStream of this end's microphone; null when the browser gave none
  let sound = null;     // AudioContext, for the two levels
  let robot = !operator; // is the robot's voice asked for? The phone always asks; the operator's page while the robot talks
  let unmuteTimer = 0, ticker = 0;
  let run = 0;          // counts every Start and every End: what comes back from an await after either is not this link's any more
  let numbers = "";     // the link in numbers, for the one who wants them
  const held = new Set(); // what holds Talk down: "button", "key"
  const links = {
    listen: { pc: null, session: null, retryAt: 0, state: "off", level: null, got: -1, gotAt: 0, player: null },
    robot: { pc: null, session: null, retryAt: 0, state: "off", level: null, got: -1, gotAt: 0, player: null },
    talk: { pc: null, session: null, retryAt: 0, state: "off", level: null, got: -1, gotAt: 0 },
  };

  // --- the two connections -------------------------------------------------------

  // `first()`: something to wait for once the offer is ready and before it is sent (take() ends the other page there).
  async function connect(way, first = null) {
    const link = links[way];
    if (!on || link.pc || Date.now() < link.retryAt) return;
    if (way === "talk" && !mic) return;
    if (way === "robot" && !robot) return;
    link.retryAt = Date.now() + RETRY_MS;
    const conn = new RTCPeerConnection();
    link.pc = conn;
    // A way that was refused for a reason (nobody sends yet, another page has the line, no sound server) goes on
    // saying so while it is asked for again. "Connecting…" every 3 s would be a blink, and End would not know
    // for that moment that another page has the line.
    if (!["waiting", "taken", "failed"].includes(link.state)) link.state = "starting";
    link.got = -1; link.gotAt = Date.now();
    if (way !== "talk") {
      conn.addTransceiver("audio", { direction: "recvonly" });
      conn.addEventListener("track", (e) => play(link, e.streams[0] || new MediaStream([e.track])));
    } else {
      conn.addTransceiver(mic.getAudioTracks()[0], { direction: "sendonly", streams: [mic] });
    }
    conn.addEventListener("connectionstatechange", () => {
      if (link.pc !== conn) return;
      if (conn.connectionState === "connected") link.state = "on";
      if (["failed", "closed", "disconnected"].includes(conn.connectionState)) close(way, "lost");
      changed();
    });
    try {
      await conn.setLocalDescription(await conn.createOffer());
      await gathered(conn);
      if (link.pc === conn && first) await first();
      if (link.pc !== conn) return; // closed before the offer was sent
      const r = await fetch(`/voice/${end}/${way}`, { method: "POST", headers: { "Content-Type": "application/sdp" }, body: conn.localDescription.sdp });
      if (link.pc !== conn) { // closed while the answer was on its way: the session MediaMTX made is let go at once
        const late = r.status === 201 && r.headers.get("Location");
        if (late) fetch(late, { method: "DELETE", keepalive: true }).catch(() => {});
        return;
      }
      // 404 on listen is the usual case: the other end does not send yet. On robot: the robot is not talking.
      // 409 on talk: another page is on this end's line already (a second panel, a second stand-in phone), and a line takes one.
      if (r.status !== 201) throw new Error(r.status === 404 ? "waiting" : r.status === 409 ? "taken" : "failed");
      link.session = r.headers.get("Location");
      await conn.setRemoteDescription({ type: "answer", sdp: await r.text() });
      if (link.pc === conn && link.state !== "on") link.state = "starting"; // taken on: the old reason is no longer true
    } catch (e) {
      if (link.pc === conn) close(way, ["waiting", "taken"].includes(e.message) ? e.message : "failed");
    }
    changed();
  }

  function close(way, state = "off") {
    const link = links[way];
    if (link.pc) link.pc.close();
    if (link.session) fetch(link.session, { method: "DELETE", keepalive: true }).catch(() => {});
    link.pc = null; link.session = null; link.state = state;
    if (way !== "talk") { link.level = null; if (link.player) link.player.srcObject = null; }
  }

  function play(link, stream) {
    // Made in script, as the drive page makes its <video>: Safari plays nothing otherwise.
    if (!link.player) { link.player = document.createElement("audio"); link.player.autoplay = true; document.body.append(link.player); }
    link.player.srcObject = stream;
    link.player.muted = quiet();
    link.player.play().catch(() => {});
    link.level = meterOf(stream);
  }
  const players = () => [links.listen.player, links.robot.player].filter(Boolean);

  // --- Talk -------------------------------------------------------------------------

  // Is this end's microphone being sent right now?
  function sending() { return on && !!mic && (!operator || open || held.size > 0); }
  // Must the other end's sound be silent right now? Only while the operator holds Talk.
  function quiet() { return operator && !open && held.size > 0; }

  function applyTalk() {
    if (mic) mic.getAudioTracks()[0].enabled = sending();
    clearTimeout(unmuteTimer);
    if (quiet()) for (const player of players()) player.muted = true;
    else if (players().some((player) => player.muted)) unmuteTimer = setTimeout(() => { if (!quiet()) for (const player of players()) player.muted = false; }, TAIL_MS);
    changed();
  }

  // --- how loud ----------------------------------------------------------------------

  function meterOf(stream) {
    if (!sound) return null;
    const node = sound.createAnalyser();
    node.fftSize = 1024;
    sound.createMediaStreamSource(stream).connect(node); // not to the speakers: the <audio> plays it
    const buf = new Float32Array(node.fftSize);
    return () => {
      node.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      const db = 10 * Math.log10(sum / buf.length + 1e-12);
      return Math.max(0, Math.min(1, (db + 60) / 60)); // -60 dB and under is 0, full scale is 1
    };
  }

  // --- once a second: try again what is down, and look at the numbers ------------------

  async function look() {
    const parts = [];
    for (const [way, label] of [["listen", "in"], ["robot", "robot"], ["talk", "out"]]) {
      const conn = links[way].pc;
      if (!conn || links[way].state !== "on") continue;
      let rtp = null, codec = null, pair = null;
      const stats = await conn.getStats();
      stats.forEach((s) => {
        if (s.type === (way === "talk" ? "outbound-rtp" : "inbound-rtp")) rtp = s;
        if (s.type === "candidate-pair" && s.nominated && s.state === "succeeded") pair = s;
      });
      if (rtp && rtp.codecId) codec = stats.get(rtp.codecId);
      const bits = [label + ":"];
      if (codec) bits.push(`${codec.mimeType.replace("audio/", "")} ${codec.clockRate} Hz`);
      // A sender that is there sends all the time, silence too (a microphone that is switched off gives empty
      // frames, and they are sent). So no new packet means the other end is gone or was changed for another one,
      // and the browser itself takes ten seconds and more to say so. The same for what this end sends: when
      // another page took the line, MediaMTX closed this one's transport and nothing leaves any more.
      const shut = way === "talk" && ["closed", "failed"].includes(conn.getSenders()[0]?.transport?.state);
      if (rtp) {
        const got = (way === "talk" ? rtp.packetsSent : rtp.packetsReceived) || 0;
        if (got !== links[way].got) { links[way].got = got; links[way].gotAt = Date.now(); }
      }
      if (shut || (rtp && Date.now() - links[way].gotAt > STALL_MS)) {
        if (links[way].pc === conn) { close(way, "lost"); links[way].retryAt = 0; changed(); } // asked for again at the next tick
        continue;
      }
      if (way !== "talk" && rtp) {
        if (rtp.jitterBufferEmittedCount) bits.push(`held ${Math.round(1000 * rtp.jitterBufferDelay / rtp.jitterBufferEmittedCount)} ms`);
        bits.push(`lost ${rtp.packetsLost || 0} of ${(rtp.packetsReceived || 0) + (rtp.packetsLost || 0)}`);
      }
      if (pair && pair.currentRoundTripTime != null) bits.push(`there and back ${Math.round(1000 * pair.currentRoundTripTime)} ms`);
      parts.push(bits.join(" "));
    }
    if (on) numbers = parts.join("  ·  ");
  }

  function tick() {
    if (!on) return;
    connect("listen");
    connect("robot");
    connect("talk");
    look().catch(() => {}).then(changed);
  }

  // --- what the page calls -------------------------------------------------------------

  async function start() {
    if (on) return;
    on = true;
    const mine = ++run;
    changed();
    sound = new (window.AudioContext || window.webkitAudioContext)();
    let stream = null, why = "";
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) { why = e.message; }
    // Ended while the browser was asking for the microphone, and perhaps started again: this microphone is
    // nobody's. It is closed, and the Start that came after goes on with its own.
    if (mine !== run) { if (stream) stream.getTracks().forEach((t) => t.stop()); return; }
    if (stream) {
      mic = stream;
      mic.getAudioTracks()[0].enabled = false; // nothing is sent until applyTalk says so
      links.talk.level = meterOf(mic);
      said("");
    } else {
      mic = null;
      links.talk.state = "no microphone";
      said(`No microphone: ${why}. You can listen, but ${other} will not hear you.`);
    }
    applyTalk();
    ticker = setInterval(tick, 1000);
    tick();
  }

  function stop() {
    on = false;
    run++;
    held.clear();
    clearInterval(ticker);
    clearTimeout(unmuteTimer);
    close("listen"); close("robot"); close("talk");
    if (mic) mic.getTracks().forEach((t) => t.stop());
    mic = null;
    if (sound) sound.close().catch(() => {});
    sound = null; links.talk.level = null;
    for (const link of [links.listen, links.robot]) if (link.player) { link.player.remove(); link.player = null; }
    numbers = "";
    said("");
    changed();
  }

  // The way out when another page has the line (an old tab, or one that died): end that one and talk from here.
  // The other page is ended only when this page's offer is ready to go: that page asks for the line again as
  // soon as it sees it is gone, and the one that pressed the button must be there first.
  async function take() {
    if (!on || !mic) return;
    close("talk", "starting"); // an offer on its way would be answered "taken"; and the button goes: one press, one take
    links.talk.retryAt = 0;
    changed();
    await connect("talk", () => fetch("/voice/operator/take", { method: "POST" }).catch(() => {}));
  }

  addEventListener("pagehide", () => { if (on) stop(); });

  return {
    start, end: stop, take,
    hold(what) { if (on && mic && links.talk.state !== "taken") { held.add(what); applyTalk(); } },
    release(what) { if (held.delete(what)) applyTalk(); },
    releaseAll() { if (held.size) { held.clear(); applyTalk(); } },
    setOpen(value) { open = !!value && !!mic; held.clear(); applyTalk(); }, // nothing to keep open without a microphone
    // Play the robot's own voice, or stop asking for it. The operator's page asks while the robot talks.
    hearRobot(value) {
      if (robot === !!value) return;
      robot = !!value;
      if (!robot) close("robot"); else if (on) { links.robot.retryAt = 0; connect("robot"); }
      changed();
    },
    // How loud each direction is right now, 0 to 1.
    levels: () => ({
      in: on && links.listen.level ? links.listen.level() : 0,
      robot: on && links.robot.level ? links.robot.level() : 0,
      out: links.talk.level && sending() ? links.talk.level() : 0,
    }),
    get on() { return on; },
    get open() { return open && !!mic; },
    get mic() { return !!mic; },
    get holding() { return held.size > 0; },
    get hears() { return links.listen.state; },  // off, starting, on, waiting, lost, failed
    get heard() { return links.talk.state; },    // those, and: taken, no microphone
    get robot() { return links.robot.state; },   // as hears; "waiting": the robot is not talking
    get sending() { return sending(); },
    get quiet() { return quiet(); },
    get numbers() { return numbers; },
  };
}
