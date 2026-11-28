// Capture one short exercise turn. Only the application server contacts Gradium.
const rate = 24000;
const maxSeconds = 12;

export async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    throw new Error("Microphone capture requires HTTPS or localhost and a compatible browser.");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  let recorder;
  try {
    recorder = new MediaRecorder(stream, { audioBitsPerSecond: 64000 });
  } catch (error) {
    stream.getTracks().forEach((track) => track.stop());
    throw error;
  }

  const chunks = [];
  let timer;
  function stop() {
    if (recorder.state !== "inactive") recorder.stop();
  }
  function release() {
    clearTimeout(timer);
    stream.getTracks().forEach((track) => track.stop());
    window.removeEventListener("pagehide", stop);
  }

  const finished = new Promise((resolve, reject) => {
    recorder.ondataavailable = (event) => {
      if (event.data.size) chunks.push(event.data);
    };
    recorder.onerror = () => {
      release();
      reject(new Error("The microphone recording failed."));
    };
    recorder.onstop = async () => {
      release();
      try {
        const recording = new Blob(chunks, { type: recorder.mimeType });
        if (!recording.size) throw new Error("No audio was captured.");
        // decodeAudioData resamples to the OfflineAudioContext's sample rate.
        const decoder = new OfflineAudioContext(1, 1, rate);
        const decoded = await decoder.decodeAudioData(await recording.arrayBuffer());
        const length = Math.min(decoded.length, rate * maxSeconds);
        const bytes = new Uint8Array(length * 2);
        const data = new DataView(bytes.buffer);
        const channels = Array.from({ length: decoded.numberOfChannels }, (_, i) =>
          decoded.getChannelData(i),
        );
        for (let i = 0; i < length; i++) {
          let value = 0;
          for (const channel of channels) value += channel[i] / channels.length;
          const bounded = Math.max(-1, Math.min(1, value));
          data.setInt16(i * 2, Math.round(bounded * (bounded < 0 ? 32768 : 32767)), true);
        }
        resolve(bytes);
      } catch (error) {
        reject(error);
      }
    };
  });
  // The timer can finish a recording before the user releases the button.
  finished.catch(() => {});
  try {
    recorder.start();
    window.addEventListener("pagehide", stop);
    timer = setTimeout(stop, maxSeconds * 1000);
  } catch (error) {
    release();
    throw error;
  }
  return {
    finished,
    stop() {
      stop();
      return finished;
    },
  };
}

const directions = new Map([
  ["forward", [0.25, 0]],
  ["back", [-0.25, 0]],
  ["left", [0, 0.25]],
  ["right", [0, -0.25]],
  ["stop", [0, 0]],
]);
const destinations = new Map([
  ["show activity", ["events", "Activity"]],
  ["open venue research", ["venue", "Venue research"]],
  ["open handoff brief", ["brief", "Handoff brief"]],
]);
export const patientIntro =
  "Hello, this is a training audio check. Can you hear me? Say yes or repeat.";

// A proposal is inert. Re-evaluate the current exercise context at confirmation.
export function proposeVoiceAction(context) {
  const { granted, consented, role, id, epoch, simulated, driveReady } = context;
  if (!granted || !consented || !id || !context.words.trim()) return null;
  const words = context.words
    .trim()
    .toLowerCase()
    .replace(/[.!?]+$/, "")
    .trim();
  let action;
  if (role === "Volunteer" && directions.has(words) && simulated && driveReady) {
    action = {
      type: "motion",
      vector: directions.get(words),
      connection: context.connection,
      mapControl: !!context.mapControl,
      label:
        words === "stop"
          ? "Stop this simulator."
          : context.mapControl
            ? "Request a 25 cm step " + words + " on this simulator’s map."
            : "Move this simulator " + words + " for 200 milliseconds at quarter speed.",
    };
  } else if (role === "Medic" && destinations.has(words)) {
    const [tab, name] = destinations.get(words);
    action = { type: "tab", tab, label: "Open " + name + " on this device." };
  } else if (role === "Patient actor") {
    const repeat = ["repeat", "please repeat", "repeat that"].includes(words);
    const heard = [
      "yes",
      "yes i can",
      "yes i can hear you",
      "i can hear you",
      "yes, i can hear you",
    ].includes(words);
    const reply = heard
      ? "Thank you. Your training audio check is complete."
      : repeat
        ? patientIntro
        : "For this training audio check, say yes if you hear me. Say repeat to hear the prompt again.";
    action = {
      type: "reply",
      reply,
      label: "Play the practice assistant’s reply: “" + reply + "”",
    };
  } else return null;
  return { ...action, id, role, epoch, words: context.words };
}
export function confirmVoiceAction(proposal, current) {
  if (
    !proposal ||
    ["id", "role", "epoch", "words"].some((field) => proposal[field] !== current[field])
  )
    return null;
  if (proposal.type === "motion" &&
      (proposal.connection !== current.connection || proposal.mapControl !== !!current.mapControl))
    return null;
  return proposeVoiceAction(current);
}
