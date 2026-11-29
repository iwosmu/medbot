// A fictional voice check-in for a person reported by the station simulator.
import { h } from "./menu/dom.js";
import { state, on } from "./state.js";

export function mountStagedCheckin(host) {
  const consent = h("input", {type:"checkbox"});
  const ask = h("button", {class:"button", type:"button", text:"Run simulated check-in"});
  const note = h("button", {class:"button", type:"button", text:"Save exchange to mission notebook", hidden:true});
  const status = h("p", {role:"status"});
  const transcript = h("div");
  const card = h("section", {class:"sec", hidden:true, "aria-label":"Fictional participant check-in"},
    h("h2", {text:"Fictional participant check-in"}),
    h("label", {}, consent, " Share this fictional exchange with Gemini and Gradium."),
    ask, status, transcript, note);
  host.append(card);

  let contact = null, busy = false, exchange = null;
  function refresh() {
    const search = state.twin?.search;
    const current = state.online && search?.reported?.id ? search.reported.id : null;
    if (current !== contact) {
      contact = current;
      busy = false;
      exchange = null;
      consent.checked = false;
      status.textContent = "";
      transcript.querySelectorAll("audio").forEach(element => element.pause());
      transcript.replaceChildren();
      note.hidden = true;
    }
    card.hidden = !current;
    ask.disabled = !current || !consent.checked || busy;
    note.disabled = !consent.checked || busy;
  }

  async function post(path, body) {
    const res = await fetch(path, {method:"POST", cache:"no-store",
      ...(body ? {headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {})});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "The exercise service is unavailable.");
    return data;
  }

  consent.onchange = refresh;
  ask.onclick = async () => {
    const id = contact;
    if (!id || !consent.checked || busy) return;
    busy = true;
    refresh();
    status.textContent = "Generating the simulated voices and transcribing the reply…";
    try {
      const result = await post("/api/fleet/cerber/voice/simulated-check-in?" +
        new URLSearchParams({incident_id:id, drill_consent:"true"}));
      if (id !== contact) return;
      exchange = result;
      transcript.replaceChildren();
      for (const [role, words, wav] of [["Cerber", result.robot_question, result.robot_audio],
                                        ["Simulated participant", result.participant_reply, result.participant_audio]]) {
        transcript.append(h("p", {text:role + " · " + words}), h("audio", {controls:true, preload:"none",
          src:"data:audio/wav;base64," + wav, "aria-label":role + " audio"}));
      }
      status.textContent = result.model + " selected the opening. Gradium read it aloud and transcribed the simulated reply.";
      note.hidden = false;
    } catch (error) {
      if (id === contact) status.textContent = error.message;
    } finally { if (id === contact) { busy = false; refresh(); } }
  };
  note.onclick = async () => {
    const id = contact;
    if (!id || !exchange || !consent.checked || busy) return;
    busy = true;
    refresh();
    try {
      const words = "Fictional exercise. Cerber asked: " + exchange.robot_question +
        " Gradium transcribed the simulated participant: " + exchange.participant_reply;
      const result = await post("/api/fleet/cerber/notes", {consent:true, conversation_outcome:words.slice(0,400)});
      if (id !== contact) return;
      status.textContent = result.status === "saved" ? "Exchange saved to the mission notebook." :
        result.reason || "Notebook request processed.";
      note.hidden = result.status === "saved";
    } catch (error) {
      if (id === contact) status.textContent = error.message;
    } finally { if (id === contact) { busy = false; refresh(); } }
  };
  on("online",refresh);
  on("twin",refresh);
  refresh();
  return card;
}
