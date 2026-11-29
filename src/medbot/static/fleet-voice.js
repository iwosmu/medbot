// Capture one short operator command. Only the application server contacts Gradium.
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

const tabNames = {
  control: "Robot access",
  venue: "Venue research",
  brief: "Handoff brief",
  voice: "Voice commands",
  events: "Activity",
};
const wordsOf = (value) =>
  value
    .toLowerCase()
    .trim()
    .replace(/[’‘]/g, "'")
    .replace(/[.,!?;:]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();

// One turn proposes one action. Compound and explicitly negated requests need clarification.
export function ambiguousCommand(text) {
  const words = wordsOf(text);
  return (
    !words ||
    /\b(?:not|never|don't|dont|do not|instead|unless|then|except|ignore)\b/.test(words) ||
    /\b(?:and|or)\b/.test(words) ||
    new Set(words.match(/\b(?:left|right|forward|forwards|backwards?|stop)\b/g)).size > 1
  );
}

function simpleIntent(context) {
  let words = wordsOf(context.words)
    .replace(/^hey (?:cerber|medbot) /, "")
    .replace(/^(?:(?:please|can you|could you|would you) )+/, "")
    .replace(/ please$/, "");
  if (ambiguousCommand(words)) return null;
  if (context.role !== "Medic") return null;
  if (
    /^(?:search|research|look up|find) (?:this |the |current )?(?:venue|event|public notices|entrances|maps?)$/.test(
      words,
    )
  )
    return "search";
  words = words
    .replace(
      /^(?:(?:show|open|view|see|switch|go|take me|bring up|pull up|select|choose)(?: me)?(?: over)?(?: to)? )?(?:the |my )?/,
      "",
    )
    .replace(/ (?:tab|page|panel|please)$/, "");
  const tabs = {
    activity: "events",
    "mission activity": "events",
    timeline: "events",
    "mission history": "events",
    "recent trials": "events",
    telemetry: "events",
    access: "control",
    "robot access": "control",
    venue: "venue",
    "venue research": "venue",
    "venue information": "venue",
    handoff: "brief",
    "handoff brief": "brief",
    "medic handoff": "brief",
    "handoff report": "brief",
    "voice commands": "voice",
    voice: "voice",
  };
  if (Object.hasOwn(tabs, words)) return "tab:" + tabs[words];
  if (/^(?:robot )?controls?$/.test(words)) return "planning";
  if (/^(?:3d |planning |3d planning )?(?:map|planner|planning)$/.test(words)) return "planning";
  if (/^(?:after[- ]action(?: review| report)?|debrief|mission review)$/.test(words))
    return "review";
  const index = ["one", "two", "three"].indexOf(words.split(" ").at(-1)) + 1;
  for (const [i, s] of (context.sites || []).entries()) {
    if (
      [s.location, s.planning_map_name].some(name => name && words === wordsOf(name.replace(/[-_]/g, " "))) ||
      words === wordsOf(s.name) ||
      (/^(?:robot|cerber|site|location) (?:0?[123]|one|two|three)$/.test(words) &&
        (index || Number(words.split(" ").at(-1))) === i + 1)
    )
      return "site:" + s.robot_id;
  }
  return null;
}

function buildProposal(context, intent) {
  const { consented, role, id, epoch } = context;
  if (role !== "Medic" || !consented || !id || !context.words.trim() || !intent) return null;
  let action;
  const [family, value] = intent.split(":");
  if (family === "tab" && Object.hasOwn(tabNames, value)) {
    action = { type: "tab", tab: value, label: "Open " + tabNames[value] + "." };
  } else if (family === "site") {
    const target = context.sites?.find((s) => s.robot_id === value);
    if (!target) return null;
    action = {
      type: "site",
      target: value,
      label: "Switch to " + target.name + ".",
    };
  } else if (["search", "planning", "review"].includes(intent)) {
    action = {
      type: intent,
      label: {
        search: "Search the selected venue with Tavily.",
        planning: "Open the selected robot’s planning panel.",
        review: "Open the after-action review.",
      }[intent],
    };
  }
  return action ? { ...action, id, role, epoch, words: context.words, intent } : null;
}

export function proposeVoiceAction(context, interpreted) {
  if (ambiguousCommand(context.words)) return null;
  return buildProposal(context, interpreted || simpleIntent(context));
}

export function confirmVoiceAction(proposal, current) {
  if (!proposal || ["id", "role", "epoch", "words"].some((key) => proposal[key] !== current[key]))
    return null;
  return proposeVoiceAction(current, proposal.intent);
}
