// The menu's switch between the panel's two looks: the light one (tokens.css) and the dark "ops" one (ops.css).
// The look is chosen by the small script in index.html's head, before anything is drawn, because the scene
// reads the colours once, when it is built. So the switch is a link: it loads the page again with ?theme=,
// and the head's script keeps the choice (localStorage "medbot.theme").

export function addThemeSwitch(where) {
  if (!where) return;
  const ops = document.documentElement.dataset.theme === "ops";
  const to = new URL(location.href);
  to.searchParams.set("theme", ops ? "light" : "ops");
  const link = document.createElement("a");
  link.className = "link theme-switch";
  link.href = to.pathname + to.search + to.hash;
  link.textContent = ops ? "Light" : "Dark";
  link.title = ops ? "The light look (loads the page again)" : "The dark ops look (loads the page again)";
  where.append(" · ", link);
}
