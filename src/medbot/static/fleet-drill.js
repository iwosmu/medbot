// The only camera source here is the canvas rendered by the selected simulation.
const $ = (id) => document.getElementById(id);
const el = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function encoded(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(new Error("Could not read the simulated clip."));
    reader.readAsDataURL(blob);
  });
}

export async function recordCamera(canvas, draw, active) {
  if (!draw()) throw new Error("The robot camera is waiting for a simulated pose.");
  const mime = ["video/webm;codecs=vp8", "video/webm"].find((m) =>
    globalThis.MediaRecorder?.isTypeSupported(m));
  let recorder, stream, clip, release;
  const chunks = [];
  try {
    if (mime && canvas.captureStream) {
      try {
        stream = canvas.captureStream(8);
        recorder = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 420000 });
        clip = new Promise((resolve) => { release = resolve; });
        recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
        recorder.onstop = recorder.onerror = release;
        recorder.start();
      } catch { recorder = null; }
    }
    const start = performance.now();
    const frames = [];
    for (let tick = 0; tick <= 16; tick++) {
      if (tick) await delay(110);
      if (!active() || !draw()) throw new Error("Camera capture ended when the encounter changed.");
      if (tick % 8 === 0) {
        frames.push({ at_ms: tick ? Math.round(performance.now() - start) : 0,
          jpeg: canvas.toDataURL("image/jpeg", 0.72).split(",")[1] });
      }
    }
    const capture = { frames, still_index: 1 };
    if (recorder?.state === "recording") {
      recorder.stop();
      await Promise.race([clip, delay(1800)]);
      const video = new Blob(chunks, { type: "video/webm" });
      if (video.size > 0 && video.size <= 2 * 1024 * 1024) capture.video_webm = await encoded(video);
    }
    return capture;
  } finally {
    if (recorder?.state === "recording") recorder.stop();
    stream?.getTracks().forEach((track) => track.stop());
  }
}

export function mountPatientDrill({ read, post, openAccess }) {
  const scene = $("scene"), canvas = $("drill-camera"), select = $("drill-person");
  let id = null, abort, timer, roster = [], range = 0, reports = {}, personId = "";
  let operation = 0, pending = false, waiting = false, visible = false, interviewRequest;
  let pollBusy = false, reportStamp = "", turnStamp = "", markerStamp = "";
  let previewTimer = null, historyStamp = "";
  const path = (suffix) => "/api/fleet/" + encodeURIComponent(id) + "/" + suffix;
  const selected = () => roster.find((p) => p.id === personId);
  const current = (op) => !!id && op === operation && !abort.signal.aborted;
  const draw = () => !!selected()?.nearby && !!scene.view?.renderEncounter?.(personId, canvas);
  function status(message, problem = false) {
    $("drill-status").textContent = message;
    $("drill-status").classList.toggle("error", problem);
  }
  function venueReferences(box, evidence) {
    const lookup = evidence?.R0;
    if (!lookup) return;
    const details = el("details", "");
    details.append(el("summary", "Venue sources at drill finish"));
    if (lookup.status === "no_saved_lookup") {
      details.append(el("p", "No venue search was saved for this mission."));
    } else {
      details.append(el("p", [lookup.venue, lookup.berlin_calendar_date && "Berlin calendar date " + lookup.berlin_calendar_date,
        lookup.retrieved_at && "Retrieved " + lookup.retrieved_at].filter(Boolean).join(" · ")));
      function sourceLink(parent, title, url) {
        if (!/^https?:\/\//i.test(url)) return;
        const a = el("a", title);
        a.href = url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        parent.append(a);
      }
      const schedule = lookup.schedule_check;
      if (schedule) {
        const state = {matched: "Dated organizer entry found", no_match: "No matching dated entry found on this page",
          unavailable: "Organizer page unavailable"}[schedule.status];
        const row = el("p", (state || "Schedule checked") + " · ");
        sourceLink(row, schedule.venue_scope || "Organizer page", schedule.url);
        details.append(row);
      }
      for (const [id, source] of Object.entries(evidence)) {
        if (!/^R[1-5]$/.test(id)) continue;
        const row = el("p", id + " · ");
        sourceLink(row, source.title || source.url, source.url);
        details.append(row);
        if (source.quoted_excerpt) details.append(el("blockquote", source.quoted_excerpt));
        if (source.page_publication_date) details.append(el("small", "Page published " + source.page_publication_date));
      }
    }
    box.append(details);
  }
  function reportCopy(box, data) {
    if (!data?.summary) return;
    box.append(el("p", data.summary));
    for (const [label, values] of [["Improvements", data.improvements], ["Needs confirmation", data.unknowns]]) {
      if (!values?.length) continue;
      const list = el("ul", "");
      for (const value of values) list.append(el("li", value));
      box.append(el("strong", label), list);
    }
    box.append(el("small", [data.model, ...(data.source_ids || [])].filter(Boolean).join(" · ")));
    const ledger = data.evidence?.T1, archive = data.evidence?.C1;
    if (ledger?.counts) {
      const details = el("details", ""), list = el("ul", "");
      details.append(el("summary", "Mission database evidence"));
      for (const [kind, count] of Object.entries(ledger.counts)) {
        list.append(el("li", kind.replaceAll("_", " ") + " · " + count));
      }
      details.append(el("p", "SQLite events exported by review time · " + ledger.exported_rows),
        el("p", "ClickHouse at review time · " + (archive?.status || "unknown")), list);
      box.append(details);
    }
    venueReferences(box, data.evidence);
  }
  function paint() {
    const p = selected(), result = reports.encounters?.[personId];
    const finished = !!reports.finished;
    $("drill-distance").textContent = p
      ? (p.nearby ? "Within speaking distance" : "Speaking range " + range + " m") +
        " · " + Number(p.distance_m).toFixed(1) + " m from " + p.name
      : "Waiting for a reachable person on this map.";
    select.disabled = pending || !roster.length;
    $("drill-start").disabled = !p || finished || pending;
    $("drill-start").textContent = p?.nearby ? "Interview here" : "Approach and interview";
    $("drill-cancel").hidden = !interviewRequest || finished;
    $("drill-generate").hidden = !p || (!p.turns.length && !result) || (finished && result?.status !== "pending");
    $("drill-generate").disabled = pending || !$("drill-consent").checked ||
      (!p?.nearby && result?.status !== "pending");
    $("drill-generate").textContent = result?.status === "pending" ? "Retry saved camera report" : "Generate camera report";
    for (const action of ["drill-crew", "drill-observe"]) {
      $(action).hidden = !result?.summary || finished;
      $(action).disabled = pending;
    }
    $("drill-finish").disabled = pending || !$("drill-consent").checked || !!reports.after_action?.summary;
    $("drill-finish").textContent = finished ? (reports.after_action?.summary ? "Drill finished" : "Retry after-action review") : "Finish drill and generate review";
    const turns = JSON.stringify([personId, p?.turns]);
    if (turnStamp !== turns) {
      turnStamp = turns;
      const box = $("drill-turns"); box.replaceChildren();
      for (const t of p?.turns || []) {
        const questioner = t.question_source === "gemini" ? "Cerber · Gemini" :
          t.question_source === "scripted_fallback" ? "Cerber · scripted fallback" : "Cerber";
        for (const [speaker, text] of [[questioner, t.question], [p.name, t.answer]]) {
          const line = el("p", "");
          line.append(el("strong", speaker), document.createTextNode(text));
          box.append(line);
        }
      }
      if (!box.children.length) box.append(el("p", "Approach the person to start a conversation."));
    }
    const stamp = JSON.stringify([personId, result, reports.after_action]);
    if (reportStamp !== stamp) {
      reportStamp = stamp;
      const box = $("drill-report"); box.replaceChildren();
      if (result?.summary) {
        box.append(el("strong", result.priority === "review_now" ? "Medic review requested now" : "Routine medic review"));
        reportCopy(box, result);
        if (result.decision) box.append(el("p", "Medic decision · " + result.decision.replaceAll("_", " ")));
      } else box.append(el("p", result?.status === "pending" ? "Camera evidence saved. Retry when Gemini is available." : "A recorded encounter can be sent to Gemini for review."));
      if (result?.media) {
        const details = el("details", "");
        details.append(el("summary", "Review recorded camera evidence"));
        if (result.media.still_url) {
          const img = new Image(); img.alt = "Selected still from the simulated camera"; img.src = result.media.still_url;
          details.append(img);
        }
        if (result.media.video_url) {
          const v = document.createElement("video"); v.controls = true; v.preload = "none"; v.src = result.media.video_url;
          details.append(v);
        }
        box.append(details);
      }
      const after = $("drill-after-result"); after.replaceChildren(); reportCopy(after, reports.after_action);
    }
    const history = JSON.stringify(reports.previous || []);
    if (history !== historyStamp) {
      historyStamp = history;
      const list = $("drill-history-list"); list.replaceChildren();
      for (const trial of reports.previous || []) {
        const detail = el("details", ""), name = el("summary", trial.finished_at || trial.mission_id);
        detail.append(name);
        if (trial.after_action?.summary) reportCopy(detail, trial.after_action);
        else {
          const retry = el("button", "Generate saved exercise review");
          retry.type = "button";
          retry.onclick = () => finish(trial.mission_id);
          detail.append(retry);
        }
        list.append(detail);
      }
      $("drill-history").hidden = !list.children.length;
    }
  }
  async function load(signal, includeReports = false) {
    const [snapshot, serverReports] = await Promise.all([
      read(path("encounters"), { signal }),
      includeReports ? read(path("drill/reports"), { signal }) : Promise.resolve(null),
    ]);
    if (signal.aborted) return;
    roster = snapshot.people;
    range = snapshot.range_m;
    if (serverReports) reports = serverReports;
    if (!selected()) personId = [...roster].sort((a,b) => a.distance_m-b.distance_m)[0]?.id || "";
    const markers = JSON.stringify(roster.map(({id,name,x,y,yaw,color}) => [id,name,x,y,yaw,color]));
    if (markers !== markerStamp) {
      markerStamp = markers;
      scene.view?.setPeople?.(roster);
      select.replaceChildren();
      for (const p of roster) select.add(new Option(p.name, p.id));
    }
    select.value = personId;
    paint();
  }
  async function poll() {
    if (!id || pollBusy) return;
    const signal = abort.signal;
    pollBusy = true;
    try {
      await load(signal, !reports.mission_id || reports.finished && !reports.after_action?.summary);
      if (!signal.aborted && waiting && selected()?.nearby) {
        waiting = false;
        scene.walk?.stop();
        void interview(operation);
      }
    } catch (error) { if (!signal.aborted) status(error.message, true); }
    finally { if (!signal.aborted) { pollBusy = false; timer = setTimeout(poll, visible || waiting ? 1000 : 3500); } }
  }
  function cameraPreview() {
    clearInterval(previewTimer);
    previewTimer = null;
    if (!visible || !id) return;
    const render = () => {
      if (document.hidden || !selected()) return;
      const ok = draw();
      if (!ok) canvas.getContext("2d")?.clearRect(0, 0, canvas.width, canvas.height);
      $("drill-camera-label").textContent = ok ? "Simulated robot camera · " + selected().name :
        (selected().nearby ? "Waiting for the simulated pose…" : "Approach " + selected().name + " to see the camera.");
    };
    render();
    previewTimer = setInterval(render, 200);
  }
  function setSite(next) {
    if (next === id) return;
    interviewRequest?.abort(); interviewRequest = null; abort?.abort(); ++operation;
    clearTimeout(timer); clearInterval(previewTimer);
    waiting = pending = pollBusy = false;
    id = next; roster = []; reports = {}; personId = "";
    reportStamp = turnStamp = historyStamp = markerStamp = "";
    select.replaceChildren(); scene.view?.setPeople?.([]);
    canvas.getContext("2d")?.clearRect(0,0,canvas.width,canvas.height);
    $("drill-work").hidden = !id; $("drill-unlock").hidden = !!id;
    $("drill-scope").hidden = !!id;
    $("drill-consent").checked = $("drill-audio").checked = false;
    status("");
    if (id) { abort = new AbortController(); paint(); cameraPreview(); void poll(); }
  }
  function setVisible(on) {
    visible = on;
    cameraPreview();
    if (visible && id && !pollBusy) { clearTimeout(timer); void poll(); }
  }
  function selectPerson(next) {
    if (pending || !roster.some((p) => p.id === next)) return;
    personId = select.value = next;
    status(""); paint(); cameraPreview();
  }
  async function narrate(turn, op) {
    if (!$("drill-audio").checked || !current(op)) return;
    await new Promise((resolve) => {
      const signal = interviewRequest?.signal || abort.signal;
      function done() { clearTimeout(timer); signal.removeEventListener("abort", done); resolve(); }
      const timer = setTimeout(done, 30000);
      signal.addEventListener("abort", done, {once:true});
      document.dispatchEvent(new CustomEvent("medbot:speak-encounter", {
        detail: {robotId:id, turn, consented:true, done},
      }));
    });
  }
  async function cameraReport(op, recorded) {
    const signal = interviewRequest?.signal || abort.signal;
    if (!$("drill-consent").checked) throw new Error("Enable sharing the simulated exercise with Gemini first.");
    let evidence = {};
    const retry = reports.encounters?.[personId]?.status === "pending";
    if (!retry) {
      status("Recording a short robot-camera clip and selecting a still…");
      evidence = recorded ?? await recordCamera(canvas, draw, () => current(op) && $("drill-consent").checked);
    }
    if (!current(op) || !$("drill-consent").checked) return;
    status("Gemini is reviewing the camera evidence and exercise dialogue…");
    await post(path("drill/encounters/" + encodeURIComponent(personId) + "/report"),
      {drill_consent:true,...evidence}, signal);
    if (current(op)) status("Encounter report ready for the medic.");
  }
  async function complete(op, run) {
    const signal = abort.signal;
    try { await run(); }
    catch (e) { if (current(op)) status(e.message, true); }
    finally {
      if (current(op)) {
        interviewRequest = null;
        waiting = pending = false;
        try { await load(signal, true); } catch (e) { if (current(op)) status(e.message, true); }
        if (current(op)) paint();
      }
    }
  }
  function interview(op) {
    return complete(op, async () => {
      const signal = interviewRequest.signal, target = personId;
      // Capture the encounter as the first question is asked, in parallel with the dialogue.
      const capture = $("drill-consent").checked && !reports.encounters?.[target]
        ? recordCamera(canvas, draw, () => current(op) && $("drill-consent").checked)
            .then((media) => ({media}), (error) => ({error}))
        : null;
      for (const topic of ["check_in","help","message"]) {
        if (!current(op)) return;
        if (selected()?.turns.some((t) => t.topic === topic)) continue;
        status("Cerber is checking in with " + selected().name + "…");
        const answer = await post(path("encounters/" + encodeURIComponent(target) + "/ask"),
          {topic, gemini_questions: $("drill-consent").checked}, signal);
        if (!current(op)) return;
        roster = roster.map((p) => p.id === target ? answer.person : p);
        paint();
        await narrate(answer.turn, op);
      }
      if (!current(op)) return;
      if ($("drill-consent").checked && !reports.encounters?.[target]?.summary) {
        const recording = await capture;
        if (!current(op)) return;
        if (recording?.error) throw recording.error;
        await cameraReport(op, recording?.media);
      }
      else status("Interview saved. The medic can review the conversation.");
    });
  }
  $("drill-start").onclick = () => {
    const p = selected();
    if (!id || !p || pending || reports.finished) return;
    const op = ++operation;
    interviewRequest = new AbortController();
    pending = true;
    if (p.nearby) { paint(); void interview(op); return; }
    if (!scene.walk?.goto(p.approach.x, p.approach.y)) {
      pending = false; interviewRequest = null; status("The map simulator is still connecting. Try again.", true);
    } else {
      waiting = true; status("Approaching " + p.name + ". The interview starts within speaking range.");
    }
    paint();
  };
  function cancel() {
    interviewRequest?.abort(); interviewRequest = null;
    ++operation; pending = waiting = false; scene.walk?.stop();
    document.dispatchEvent(new CustomEvent("medbot:cancel-encounter-speech"));
    status("Interview cancelled. Completed turns remain in the mission record."); paint();
  }
  function rejected(robotId, reason) {
    if (!waiting || robotId !== id) return;
    ++operation; waiting = pending = false; interviewRequest?.abort(); interviewRequest = null;
    status("The simulator could not reach the meeting point (" + String(reason).replaceAll("_", " ") + "). Choose another destination or person.", true);
    paint();
  }
  $("drill-cancel").onclick = cancel;
  $("map-stop").addEventListener("click", () => { if (waiting) cancel(); });
  $("drill-generate").onclick = () => {
    if (!id || pending) return;
    pending = true; paint();
    const op = ++operation; void complete(op, () => cameraReport(op));
  };
  function decision(value) {
    if (!id || pending || reports.finished) return;
    pending = true; paint(); const op = ++operation;
    void complete(op, async () => {
      await post(path("drill/encounters/" + encodeURIComponent(personId) + "/decision"),{decision:value},abort.signal);
      if (current(op)) status("Medic decision saved to this exercise.");
    });
  }
  $("drill-crew").onclick = () => decision("request_drill_crew");
  $("drill-observe").onclick = () => decision("continue_observation");
  function finish(missionId) {
    if (!id || pending) return;
    if (!$("drill-consent").checked) return status("Enable sharing with Gemini to generate a review.", true);
    pending = true; paint(); const op = ++operation;
    void complete(op, async () => {
      if (!missionId) scene.walk?.stop();
      status("Gemini is reviewing the saved mission record…");
      await post(path("drill/finish"), {drill_consent:true,...(missionId ? {mission_id:missionId} : {})},abort.signal);
      if (current(op)) status("After-action review saved.");
    });
  }
  $("drill-finish").onclick = () => finish();
  select.onchange = () => { personId = select.value; status(""); paint(); cameraPreview(); };
  $("drill-consent").onchange = paint;
  $("drill-unlock").onclick = openAccess;
  document.addEventListener("medbot:encounter-turn", (event) => {
    if (id && id === event.detail?.robotId) void load(abort.signal, true).catch((e) => {if(id) status(e.message,true);});
  });
  return {setSite, setVisible, selectPerson, rejected};
}
