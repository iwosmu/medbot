// The left side of the panel (docs/panel/CONTRACTS.md §6): it builds itself
// from `state`, listens with `on`, sends `tag-drag` and `fly-to`, and calls
// the api. From the top:
//
//   the header      "Cerber", whether the simulation runs, the map's name    cerber.js
//   the readings    battery, signal, state: simulated, and marked so
//   a real walk     with the real robot only: the plan, Walk here, how far   walk.js
//   search          with the simulation only: Search this room, its progress, the find   search.js
//   the controls    Stop (also Space) and the time scale; they stay in sight while the rest scrolls
//   connections     what is connected now, as a small picture (GET /api/links)   links.js
//   tags            the chips to drag onto the map, and the name box    tags.js
//   incidents       the list, the filters, the one open for editing    incidents.js
//   places          AEDs, bleed kits, exits: add, the list, the nearest; high up, as they matter in a rescue    places.js
//   fire drill      a SIMULATION of the building's fire systems: fire, smoke, detectors, sprinklers, alarm   ../drill/card.js
//   layers          what the scene draws                               layers.js
//   mission log     the events as sentences, and Export                log.js
//   one line        what the page has to say                           messages.js
//
// The look is in ../panel.css, the colours and sizes in ../tokens.css.

import { h } from "./dom.js";
import { installIcons } from "./icons.js";
import { createHeader, createReadings, createControls } from "./cerber.js";
import { createTags } from "./tags.js";
import { createWalk } from "./walk.js";
import { createSearch } from "./search.js";
import { createLinks, createLinksBar } from "./links.js";
import { createIncidents } from "./incidents.js";
import { createPlaces } from "./places.js";
import { createDrillCard } from "../drill/card.js";
import { createLayers } from "./layers.js";
import { createLog } from "./log.js";
import { createMessages } from "./messages.js";

export function createMenu(root) {
  installIcons(); // the pins in the scene take their glyphs from here
  root.setAttribute("aria-label", "Cerber's panel");
  // Only this part scrolls: the header above and the line below stay.
  const scroll = h("div", { class: "menu__scroll" },
    createReadings(),
    createWalk(),
    createSearch(),
    createControls(),
    createPlaces(),
    createDrillCard(),
    createLinks(),
    createTags(),
    createIncidents(),
    createLayers(),
    createLog());
  root.replaceChildren(createHeader(), createLinksBar(), scroll, createMessages());
}
