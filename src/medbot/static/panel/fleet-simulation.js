// Included by the server for a verified primary simulator. The native planner owns its twin socket.
import "./main.js";
import * as api from "./api.js";
import { mountSteering } from "./steering.js";

const menu = document.querySelector("#menu .menu__scroll");
const steering = mountSteering(menu, "cerber", api);
menu.querySelector(".controls").after(steering);
