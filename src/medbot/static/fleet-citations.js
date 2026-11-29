export const missionEvidenceLabels = {
  A1: "Local mission activity", A2: "ClickHouse archive", A3: "Mission stage times",
  A4: "Recorded milestones", A5: "Evidence gaps", A6: "Objective and note coverage",
  A7: "Submitted conversation accounts", A8: "Selected frame observations",
  A9: "Incident and clip records", A10: "Fresh venue lookup",
  A11: "Mission setting and measured intervals",
};

const el = (tag, text) => Object.assign(document.createElement(tag), { textContent: text });

export function citedEvidence({ robot, revision, mission, read, signal, title = "View cited evidence" }) {
  const details = el("details", ""), content = el("div", "");
  details.append(el("summary", title), content);
  let loaded = false;
  details.ontoggle = async () => {
    if (!details.open || loaded || signal.aborted) return;
    loaded = true;
    content.textContent = "Loading cited evidence…";
    try {
      const path = "/api/fleet/" + encodeURIComponent(robot) + "/brief/history/" + encodeURIComponent(revision) + "/evidence";
      const result = await read(path + (mission ? "?mission_id=" + encodeURIComponent(mission) : ""), {signal});
      if (signal.aborted || !details.isConnected) return;
      content.replaceChildren();
      for (const [ref, record] of Object.entries(result.evidence)) {
        const item = el("details", "");
        const label = missionEvidenceLabels[ref] || (ref.startsWith("O") ? "Medic observation"
          : ref.startsWith("S") ? "Public source" : ref === "F1" ? "Selected frame fingerprint" : "Mission record");
        item.append(el("summary", ref + " · " + label), el("pre", JSON.stringify(record, null, 2)));
        content.append(item);
      }
      if (!content.childElementCount) content.textContent = "No cited records were saved for this revision.";
    } catch (error) {
      if (signal.aborted || !details.isConnected) return;
      content.textContent = error.message;
      loaded = error.status === 404;
    }
  };
  return details;
}
