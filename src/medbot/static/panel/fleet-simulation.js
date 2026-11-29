// Included by the server for a verified primary simulator. The native planner owns its twin socket.
import "./main.js";
import * as api from "./api.js";
import { mountSteering } from "./steering.js";
import { mountStagedCheckin } from "./staged-checkin.js";

const menu = document.querySelector("#menu .menu__scroll");
const steering = mountSteering(menu, "cerber", api);
menu.querySelector(".controls").after(steering);
const checkin = mountStagedCheckin(menu);
menu.querySelector(".search")?.after(checkin);
