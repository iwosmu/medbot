// The verified station simulator adds the fictional check-in after the native planner builds the menu.
import "./main.js";
import { mountStagedCheckin } from "./staged-checkin.js";

const menu = document.querySelector("#menu .menu__scroll");
const checkin = mountStagedCheckin(menu);
menu.querySelector(".search")?.after(checkin);
