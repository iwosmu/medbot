// The left side of the panel (docs/panel/CONTRACTS.md §6): it builds itself
// from `state`, listens with `on`, sends `tag-drag` and `fly-to`, and calls
// the api. From the top:
//
//   the header      CERBER and one mode badge; the map's name and the links in one quiet line    cerber.js
//   the controls    Stop (also Space) and the time scale; first, and they stay in sight while the rest scrolls
//   the status      battery, signal, movement: one strip, a label over a value each                cerber.js
// Mission, what Cerber does: one row each, the button at the left, its state at the right:
//   a real walk     with the real robot only: the plan, Walk here, how far   walk.js
//   search          with the simulation only: Search this room, Explore the building (Options)   search.js
//   lead            Lead to safety (Options); Confirm / Cancel under its row   lead.js
// What the operator marks:
//   tags            the chips: click one, then the map; and the name box   tags.js
// Then the sections that open and close, one header style (fold.js), closed at the start:
//   incidents       the list, the filters, the one open for editing    incidents.js   (open when it has any)
//   places          AEDs, bleed kits, exits: add, the list, the nearest    places.js
//   rooms           the rooms and zones of the floor: find one, its card    areas.js
//   layers          what the scene draws                               layers.js
//   links           what is connected now, as a small picture (GET /api/links)   links.js
//   link loss       with the simulation only: the robot's watchdog and its walk back   recovery.js
//   fire drill      a SIMULATION of the building's fire systems   ../drill/card.js
//   mission log     the events as sentences, and Export                log.js
// The page links (MedBot home, Hub, Light/Dark) at the very end      cerber.js
//   one line        what the page has to say                           messages.js
//
// The look is in ../panel.css (and ../ops.css), the colours and sizes in ../tokens.css.

import { h } from "./dom.js";
import { installIcons } from "./icons.js";
import { createHeader, createReadings, createControls, createFooter } from "./cerber.js";
import { createRecovery } from "./recovery.js";
import { createTags } from "./tags.js";
import { createWalk } from "./walk.js";
import { createSearch } from "./search.js";
import { createLead } from "./lead.js";
import { createLinks } from "./links.js";
import { createIncidents } from "./incidents.js";
import { createPlaces } from "./places.js";
import { createDrillCard } from "../drill/card.js";
import { createRooms } from "./areas.js";
import { createLayers } from "./layers.js";
import { createLog } from "./log.js";
import { createMessages } from "./messages.js";
import { fold } from "./fold.js";

export function createMenu(root) {
  installIcons(); // the pins in the scene take their glyphs from here
  root.setAttribute("aria-label", "Cerber's panel");
  const mission = h("section", { class: "sec mission", "aria-label": "Mission" },
    h("h2", { class: "sec__label", text: "Mission" }),
    createWalk(),
    createSearch(),
    createLead());
  // Only this part scrolls: the header above and the line below stay.
  const scroll = h("div", { class: "menu__scroll" },
    createControls(),
    createReadings(),
    mission,
    createTags(),
    fold(createIncidents(), { key: "incidents" }),
    fold(createPlaces(), { key: "places" }),
    fold(createRooms(), { key: "rooms" }),
    fold(createLayers(), { key: "layers" }),
    fold(createLinks(), { key: "links" }),
    fold(createRecovery(), { key: "recovery" }),
    fold(createDrillCard(), { key: "drill" }),
    fold(createLog(), { key: "log" }),
    createFooter());
  root.replaceChildren(createHeader(), scroll, createMessages());
}
