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
const tabNames = {
  control: "Robot control",
  venue: "Venue research",
  brief: "Handoff brief",
  voice: "Voice drill",
  events: "Activity",
  encounter: "Patient drill",
};
const questionNames = {
  check_in: "How are you feeling right now?",
  help: "Would you like me to ask the medic to send someone over?",
  message: "What would you like me to tell the medic?",
};
const wordsOf = (value) =>
  value
    .toLowerCase()
    .trim()
    .replace(/[’‘]/g, "'")
    .replace(/[.,!?;:]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();

export const patientIntro =
  "Hello, this is a training audio check. Can you hear me? Say yes or repeat.";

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
  if (context.role === "Patient actor") return "audio-check";
  if (ambiguousCommand(words)) return null;
  const motion =
    /^(?:(?:move|go|drive|step|walk|head|take) (?:the |this |my )?(?:robot |cerber |simulator )?)?(?:(?:a (?:little |small )?step|a little|slightly|one step) )?(?:(?:to |towards? )?(?:the |your )?)?(right|left|forward|forwards|straight ahead|ahead|back|backward|backwards|stop)$/.exec(
      words,
    );
  if (motion) {
    const direction =
      {
        ahead: "forward",
        "straight ahead": "forward",
        forwards: "forward",
        backward: "back",
        backwards: "back",
      }[motion[1]] || motion[1];
    return "motion:" + direction;
  }
  if (/^(?:stop|halt|pause)(?: (?:the |this )?(?:robot|cerber|walk|simulator))?$/.test(words))
    return "motion:stop";
  if (
    /^(?:(?:go )?(?:talk|speak) to (?:the |a )?(?:nearest |closest )?(?:patient|person|actor)|start (?:a |an |the )?(?:patient )?(?:interview|conversation))$/.test(words)
  )
    return "interview";
  if (
    /^(?:go|move|walk|drive|approach)(?: (?:over )?to)? (?:the |a )?(?:nearest |closest |next )?(?:patient|person|actor)$/.test(
      words,
    )
  )
    return "approach";
  if (
    /^(?:how (?:are you|do you|are they|do they) feel(?:ing)?|are you (?:okay|ok)|ask .*(?:feel(?:ing)?|are okay|is okay|are ok)|check (?:in|on the patient))(?: (?:today|right now))?$/.test(
      words,
    )
  )
    return "question:check_in";
  if (
    /^(?:do you (?:want|need) (?:help|someone)|would you like (?:some )?help|ask .* (?:need|needs|want|wants|would like) (?:help|someone)(?: to come)?)$/.test(
      words,
    )
  )
    return "question:help";
  if (
    /^(?:what (?:should i|would you like me to) tell the medic|ask .* (?:what|if) .* (?:tell|message for) .*medic)$/.test(
      words,
    )
  )
    return "question:message";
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
    control: "control",
    controls: "control",
    "robot control": "control",
    venue: "venue",
    "venue research": "venue",
    "venue information": "venue",
    handoff: "brief",
    "handoff brief": "brief",
    "medic handoff": "brief",
    "handoff report": "brief",
    "patient drill": "encounter",
    encounters: "encounter",
    patients: "encounter",
    "voice drill": "voice",
    voice: "voice",
  };
  if (Object.hasOwn(tabs, words)) return "tab:" + tabs[words];
  if (/^(?:3d |planning |3d planning )?(?:map|planner|planning)$/.test(words)) return "planning";
  if (/^(?:after[- ]action(?: review| report)?|debrief|mission review)$/.test(words))
    return "review";
  const index = ["one", "two", "three"].indexOf(words.split(" ").at(-1)) + 1;
  for (const [i, s] of (context.sites || []).entries()) {
    if (
      words === wordsOf(s.location) ||
      words === wordsOf(s.name) ||
      (/^(?:robot|cerber|site|location) (?:0?[123]|one|two|three)$/.test(words) &&
        (index || Number(words.split(" ").at(-1))) === i + 1)
    )
      return "site:" + s.robot_id;
  }
  return null;
}

function buildProposal(context, intent) {
  const { granted, consented, role, id, epoch, simulated, driveReady } = context;
  if (!consented || !id || !context.words.trim() || !intent) return null;
  let action;
  const [family, value] = intent.split(":");
  if (role === "Patient actor" && granted && intent === "audio-check") {
    const words = wordsOf(context.words);
    const reply = /^(?:yes(?: i can(?: hear you)?)?|i can hear you)$/.test(words)
      ? "Thank you. Your training audio check is complete."
      : /^(?:please )?repeat(?: that)?$/.test(words)
        ? patientIntro
        : "For this training audio check, say yes if you hear me. Say repeat to hear the prompt again.";
    action = { type: "reply", reply, label: "Read back “" + reply + "”" };
  } else if (role === "Medic" && family === "tab" && Object.hasOwn(tabNames, value)) {
    action = { type: "tab", tab: value, label: "Open " + tabNames[value] + "." };
  } else if (role === "Medic" && family === "site") {
    const target = context.sites?.find((s) => s.robot_id === value);
    if (!target) return null;
    action = {
      type: "site",
      target: value,
      label: "Switch to " + target.name + " at " + target.location + ".",
    };
  } else if (role === "Medic" && ["search", "planning", "review"].includes(intent)) {
    action = {
      type: intent,
      label: {
        search: "Search the selected venue with Tavily.",
        planning: "Open this site's 3D planning map.",
        review: "Open the after-action review.",
      }[intent],
    };
  } else if (granted && simulated && ["Volunteer", "Medic"].includes(role)) {
    if (family === "motion" && directions.has(value) && driveReady) {
      action = {
        type: "motion",
        vector: directions.get(value),
        connection: context.connection,
        mapControl: !!context.mapControl,
        label:
          value === "stop"
            ? "Stop this simulator."
            : context.mapControl
              ? "Request a 25 cm step " + value + " on this simulator’s map."
              : "Move this simulator " + value + " for 200 milliseconds at quarter speed.",
      };
    } else if (["approach", "interview"].includes(intent) && context.mapControl && driveReady) {
      action = {
        type: intent,
        connection: context.connection,
        mapControl: true,
        label: intent === "approach" ? "Walk to the nearest staged person's approach point."
          : "Approach the nearest staged person and start their practice interview.",
      };
    } else if (family === "question" && Object.hasOwn(questionNames, value) && context.mapControl) {
      action = {
        type: "question",
        topic: value,
        label: "Ask the nearest person “" + questionNames[value] + "”",
      };
    }
  }
  return action ? { ...action, id, role, epoch, words: context.words, intent } : null;
}

export function proposeVoiceAction(context, interpreted) {
  if (context.role !== "Patient actor" && ambiguousCommand(context.words)) return null;
  return buildProposal(context, interpreted || simpleIntent(context));
}

export function confirmVoiceAction(proposal, current) {
  if (!proposal || ["id", "role", "epoch", "words"].some((key) => proposal[key] !== current[key]))
    return null;
  if (
    ["motion", "approach", "interview"].includes(proposal.type) &&
    (proposal.connection !== current.connection || proposal.mapControl !== !!current.mapControl)
  )
    return null;
  return proposeVoiceAction(current, proposal.intent);
}
