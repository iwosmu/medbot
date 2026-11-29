// The left side of the panel (docs/panel/CONTRACTS.md §6): it builds itself
// from `state`, listens with `on`, sends `tag-drag` and `fly-to`, and calls
// the api. From the top:
//
//   the header      "Cerber", whether the simulation runs, the map's name    cerber.js
// Stop, then how Cerber is:
//   the controls    Stop (also Space) and the time scale; first, and they stay in sight while the rest scrolls
//   the readings    battery, signal, state: simulated, and marked so
// What Cerber does:
//   a real walk     with the real robot only: the plan, Walk here, how far   walk.js
//   search          with the simulation only: the simulated search, one card with two starts (Search this room,
//                   Explore the building), its progress, the find   search.js
//   lead            Lead to safety: the plan card, then the status card and its one big button   lead.js
// What the operator marks and looks up:
//   tags            the chips: click one, then the map; and the name box   tags.js
//   incidents       the list, the filters, the one open for editing    incidents.js
//   places          AEDs, bleed kits, exits: add, the list, the nearest    places.js
//   rooms           the rooms and zones of the floor, closed at the start: find one, its card    areas.js
//   layers          what the scene draws                               layers.js
// The system, and the simulations of it:
//   connections     what is connected now, as a small picture (GET /api/links)   links.js
//   link loss       with the simulation only: the robot's watchdog and its walk back   recovery.js
//   fire drill      a SIMULATION of the building's fire systems: fire, smoke, detectors, sprinklers, alarm   ../drill/card.js
// What happened:
//   mission log     the events as sentences, and Export                log.js
//   one line        what the page has to say                           messages.js
//
// The look is in ../panel.css, the colours and sizes in ../tokens.css.

import { h } from "./dom.js";
import { installIcons } from "./icons.js";
import { createHeader, createReadings, createControls } from "./cerber.js";
import { createRecovery } from "./recovery.js";
import { createTags } from "./tags.js";
import { createWalk } from "./walk.js";
import { createSearch } from "./search.js";
import { createLead } from "./lead.js";
import { createLinks, createLinksBar } from "./links.js";
import { createIncidents } from "./incidents.js";
import { createPlaces } from "./places.js";
import { createDrillCard } from "../drill/card.js";
import { createRooms } from "./areas.js";
import { createLayers } from "./layers.js";
import { createLog } from "./log.js";
import { createMessages } from "./messages.js";

export function createMenu(root) {
  installIcons(); // the pins in the scene take their glyphs from here
  root.setAttribute("aria-label", "Cerber's panel");
  // Only this part scrolls: the header above and the line below stay.
  const scroll = h("div", { class: "menu__scroll" },
    createControls(),
    createReadings(),
    createWalk(),
    createSearch(),
    createLead(),
    createTags(),
    createIncidents(),
    createPlaces(),
    createRooms(),
    createLayers(),
    createLinks(),
    createRecovery(),
    createDrillCard(),
    createLog());
  root.replaceChildren(createHeader(), createLinksBar(), scroll, createMessages());
}
