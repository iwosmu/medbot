// Mission-scoped notes use only submitted operator inputs and the gateway's saved evidence.
const $ = (id) => document.getElementById(id);
const el = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const sourceNames = {station_camera: "Station camera", local_recording: "Local recording", upload: "Uploaded photo"};

export function mountMissionNotebook({ read, post, encode, selectedImage }) {
  let robot = null, loaded = false, closed = false, rows = [], timer, sequence = 0;
  let scope, writing = null, attachment = null, interval = 120000;
  let nativeStation = false, turns = [], turnRequest = 0;
  const status = (message) => { $("note-status").textContent = message; };
  const endpoint = () => "/api/fleet/" + encodeURIComponent(robot) + "/notes";
  const available = () => !!robot && loaded && !closed && !document.hidden;
  const permitted = () => available() && $("note-consent").checked;

  function stopAutomatic() {
    clearTimeout(timer);
    $("note-periodic").checked = false;
  }
  function paint() {
    $("notebook-inputs").disabled = !available();
    $("note-call").hidden = !nativeStation || !available();
    $("note-save").disabled = !permitted() || !!writing;
    $("note-periodic").disabled = !permitted();
    const image = selectedImage();
    $("note-frame").disabled = !available() || !!writing || !image;
    $("note-frame-label").textContent = image
      ? "Attach " + image.label + " to the next note"
      : "Pick a frame or JPEG to attach it to a note";
    for (const button of $("mission-notes").querySelectorAll("button")) {
      button.disabled = !permitted() || !!writing;
    }
  }
  function selectionChanged() {
    attachment = null;
    $("note-frame").checked = false;
    paint();
  }
  function schedule() {
    clearTimeout(timer);
    if (permitted() && $("note-periodic").checked && !writing)
      timer = setTimeout(() => void save(true), interval);
  }
  function cancelWrites() {
    stopAutomatic();
    writing?.abort();
    writing = null;
    paint();
  }
  function forgetTurns() {
    ++turnRequest;
    turns = [];
    $("note-turn").replaceChildren();
    $("note-turn-picker").hidden = true;
    $("note-use-turn").disabled = true;
  }
  async function loadTurns() {
    if (!nativeStation || !available()) return;
    forgetTurns();
    const request = turnRequest, signal = scope.signal;
    try {
      const snapshot = await read("/voice/operator/transcript", { signal });
      if (signal.aborted || request !== turnRequest || !available()) return;
      turns = (snapshot.turns || []).filter(turn => turn.final === true &&
        ["scene", "medic"].includes(turn.channel) && typeof turn.text === "string" && turn.text.trim()).slice(-20);
      if (!turns.length) {
        status("No finished turns in the last call. Write the outcome below.");
        return;
      }
      const choose = el("option", "Pick a turn");
      choose.value = "";
      $("note-turn").append(choose);
      for (const [index, turn] of turns.entries()) {
        const who = turn.channel === "scene" ? "Person" : "Medic";
        const at = new Date(turn.started * 1000);
        const when = Number.isFinite(+at) ? ", " + at.toLocaleString() : "";
        const option = el("option", who + when + ": " + turn.text);
        option.value = String(index);
        $("note-turn").append(option);
      }
      $("note-turn").value = "";
      $("note-turn-picker").hidden = false;
      status("Pick a turn from this mission only. Remove names and other personal details.");
    } catch (error) {
      if (!signal.aborted && request === turnRequest) status(error.message);
    }
  }
  $("note-load-turns").onclick = loadTurns;
  $("note-turn").onchange = () => { $("note-use-turn").disabled = !$("note-turn").value; };
  $("note-use-turn").onclick = () => {
    if (!nativeStation || !available() || !$("note-turn").value) return;
    const turn = turns[Number($("note-turn").value)];
    if (!turn) return;
    cancelWrites();
    $("note-consent").checked = false;
    selectionChanged();
    $("note-conversation").value = (turn.channel === "scene" ? "Person: " : "Medic: ") + turn.text.trim();
    forgetTurns();
    paint();
    status("Check the draft. Cut it to 400 characters before you send it to Gemini.");
    $("note-conversation").focus();
  };
  function finished() {
    closed = true;
    forgetTurns();
    cancelWrites();
    selectionChanged();
    $("note-consent").checked = false;
    status("Mission finished. Its notes are below.");
  }
  function render(notes) {
    const list = $("mission-notes");
    list.replaceChildren();
    for (const note of [...notes].reverse()) {
      const item = el("li", "");
      const at = new Date(note.created_at);
      const time = el("time", Number.isFinite(+at) ? at.toLocaleString() : "No time");
      if (Number.isFinite(+at)) time.dateTime = at.toISOString();
      item.append(time, el("small", [note.periodic ? "Periodic note" : "Medic note",
        note.model || "Gemini pending"].join(", ")));
      if (note.summary) item.append(el("p", note.summary));
      if (note.unknowns?.length) item.append(el("p", "Needs confirmation: " + note.unknowns.join(" ")));
      const evidence = el("details", "");
      evidence.append(el("summary", "Inputs and evidence"));
      if (note.objective) evidence.append(el("p", "Objective: " + note.objective));
      if (note.conversation_outcome) evidence.append(el("p", "Conversation: " + note.conversation_outcome));
      if (note.frame_source) evidence.append(el("p", "Frame: " + (sourceNames[note.frame_source] || "Unknown source")));
      for (const [id, source] of Object.entries(note.evidence || {})) {
        const description = typeof source === "string" ? source : source.description || source.title || source.kind;
        const entry = el("p", id + (note.source_ids?.includes(id) ? " (cited)" : "") + (description ? " " + description : ""));
        if (typeof source?.url === "string" && source.url.startsWith("https://")) {
          const link = el("a", " Open source");
          Object.assign(link, { href: source.url, target: "_blank", rel: "noopener noreferrer" });
          entry.append(link);
        }
        evidence.append(entry);
      }
      item.append(evidence);
      if (note.status === "pending" && !closed) {
        const retry = el("button", "Retry Gemini note");
        retry.type = "button";
        retry.onclick = () => void save(false, note);
        item.append(retry);
      }
      list.append(item);
    }
    paint();
  }
  async function refresh() {
    if (!robot || document.hidden) return;
    const call = ++sequence, signal = scope.signal;
    try {
      const response = await read(endpoint(), { signal });
      if (signal.aborted || call !== sequence) return;
      loaded = true;
      rows = response.notes || [];
      const total = response.total ?? rows.length;
      $("note-count").textContent = total > rows.length ? "Latest " + rows.length + " of " + total + " notes"
        : total === 1 ? "1 note" : total + " notes";
      if (response.period_seconds > 0) interval = Math.max(120000, response.period_seconds * 1000);
      if (!$("note-objective").value && !writing) {
        const last = [...rows].reverse().find((item) => item.objective);
        if (last) $("note-objective").value = last.objective;
      }
      if (response.finished) finished();
      render(rows);
    } catch (error) {
      if (!signal.aborted && call === sequence) {
        loaded = false;
        cancelWrites();
        status(error.message);
      }
    }
  }
  async function save(periodic = false, retry = null) {
    if (!permitted() || writing || (periodic && !$("note-periodic").checked)) return;
    if (!periodic && !retry && $("note-conversation").value.trim().length > 400) {
      status("Cut the conversation to 400 characters or fewer.");
      return;
    }
    const controller = new AbortController(), image = attachment;
    if (retry?.frame_source && (!image || image.source !== retry.frame_source)) {
      status("To retry, pick the same frame and tick attach.");
      return;
    }
    clearTimeout(timer);
    ++sequence;
    writing = controller;
    paint();
    const current = () => !controller.signal.aborted && writing === controller && permitted();
    const objective = $("note-objective").value.trim(), outcome = $("note-conversation").value.trim();
    const data = {consent: true};
    if (retry) data.retry_note_id = retry.id;
    else {
      data.periodic = periodic;
      if (!periodic && objective) data.objective = objective;
      if (!periodic && outcome) data.conversation_outcome = outcome;
    }
    try {
      if (image && (!retry || retry.frame_source)) {
        if (image.blob.type !== "image/jpeg" || image.blob.size > 1_000_000)
          throw new Error("Choose a JPEG of 1 MB or less.");
        data.image_base64 = await encode(image.blob);
        data.source = image.source;
        if (!current() || attachment !== image || selectedImage()?.blob !== image.blob) return;
        attachment = null;
        $("note-frame").checked = false;
      }
      if (!current()) return;
      status("Gemini is writing the note…");
      const result = await post(endpoint(), data, controller.signal);
      if (!current()) return;
      if (result.status === "skipped") {
        status(result.reason || "No new evidence since the last note.");
      } else {
        if (!periodic && !retry && $("note-conversation").value.trim() === outcome) $("note-conversation").value = "";
        if (result.status === "pending") stopAutomatic();
        status(result.status === "pending"
          ? "Evidence saved. The Gemini note is pending." + (result.reason ? " " + result.reason : "") : "Note saved.");
      }
      await refresh();
    } catch (error) {
      if (current()) {
        stopAutomatic();
        status(error.message);
        if ([401, 403, 409].includes(error.status)) await refresh();
      }
    } finally {
      if (writing === controller) {
        writing = null;
        paint();
        schedule();
      }
    }
  }
  $("note-save").onclick = () => void save();
  $("note-frame").onchange = () => {
    attachment = $("note-frame").checked ? selectedImage() : null;
    if (!attachment) $("note-frame").checked = false;
  };
  $("note-consent").onchange = () => {
    if (!$("note-consent").checked) {
      cancelWrites();
      selectionChanged();
    }
    paint();
  };
  $("note-periodic").onchange = () => {
    schedule();
    status($("note-periodic").checked ? "Periodic notes on." : "Periodic notes off.");
  };
  function pause() {
    forgetTurns();
    cancelWrites();
    selectionChanged();
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) pause();
    else void refresh();
  });
  window.addEventListener("pagehide", pause);
  return {
    selectionChanged, finished, refresh,
    pauseForReview() {
      pause();
      loaded = false;
      paint();
    },
    setSite(next, station = false) {
      if (robot === next && nativeStation === station) return;
      forgetTurns();
      nativeStation = station;
      scope?.abort();
      cancelWrites();
      scope = new AbortController();
      robot = next;
      loaded = closed = false;
      rows = [];
      $("note-count").textContent = "";
      $("notebook-locked").hidden = !!robot;
      $("notebook-work").hidden = !robot;
      $("note-consent").checked = false;
      $("note-objective").value = $("note-conversation").value = "";
      status("");
      selectionChanged();
      render(rows);
      void refresh();
    },
  };
}
