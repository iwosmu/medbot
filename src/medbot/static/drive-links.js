// The drive page's compact Connections line (static/panel/menu/links.js, GET /api/links).
import { createLinks } from "/static/panel/menu/links.js";

document.getElementById("links").replaceWith(createLinks({ compact: true }));
