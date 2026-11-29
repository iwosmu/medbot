// Puts the facts of state.js (window.FLORIAN) on the page: the links, the mission panels,
// the partners, the evidence row and the state. No fact is written here or in index.html.
// It also runs the page's three motions (the hero recording, the statement, the evidence
// row), and stops each of them with prefers-reduced-motion.
//
// No dependency and no request: state.js is loaded with a <script> tag before this file.

(function () {
  "use strict";

  var F = window.FLORIAN || {};
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

  // What each state means, in words. The lamp never stands without them.
  var STATES = {
    real: { lamp: "is-on", words: "Real: seen on the real robot, phone or live service" },
    bench: { lamp: "is-half", words: "Bench only: a stand-in or a simulation" },
    none: { lamp: "", words: "Not built" },
  };
  var ORDER = ["real", "bench", "none"];

  // Where a number was measured, in words, and the lamp that goes with it.
  var WHERE = {
    robot: { words: "on the robot", state: "real" },
    phone: { words: "on the phone", state: "real" },
    service: { words: "against the live service", state: "real" },
    bench: { words: "on the bench", state: "bench" },
    simulation: { words: "in simulation", state: "bench" },
  };

  var GROUPS = {
    real: "Works on the real robot, phone or service",
    bench: "Built, tried on the bench or in simulation only",
    none: "Not built yet",
  };

  // What each drawing in site/art/ shows, for a reader who cannot see it.
  var ART = {
    "plan.svg": "Line drawing: a floor plan, and a phone in the corridor that scans two rooms.",
    "cerber.svg": "Line drawing: Cerber, the four-legged robot, from the side, with a phone on its back.",
    "voice.svg": "Line drawing: a person lying on the floor, and a phone beside them with a sound wave between the two.",
    "panel.svg": "Line drawing: the operator panel, with a menu at the left and the map with its tags.",
  };

  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];

  function byId(id) { return document.getElementById(id); }
  function list(value) { return Array.isArray(value) ? value : []; }
  function text(value) { return value === undefined || value === null ? "" : String(value).trim(); }

  // A sentence for the page: a number stays on one line with its unit ("150 s", "20 %",
  // "25 × 23 m"). Only the kind of space changes, not a word or a figure.
  var UNITS = "ms|m²|m³|mm|cm|km|min|kHz|Hz|dBm|Wh|M|m|s|h|%";
  var TIED = new RegExp("(\\d) (?=(?:" + UNITS + ")(?![A-Za-z0-9])|×)|(×) (?=\\d)", "g");
  function prose(value) { return text(value).replace(TIED, "$1$2\u00A0"); }

  function el(tag, className, content) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (content !== undefined) node.textContent = content;
    return node;
  }

  function lamp(state) {
    var node = el("span", "lamp " + (STATES[state] || STATES.none).lamp);
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  // "2026-11-28" becomes "28 November 2026". Anything else is shown as it is written.
  function day(iso) {
    var parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text(iso));
    if (!parts || !MONTHS[Number(parts[2]) - 1]) return text(iso);
    return Number(parts[3]) + " " + MONTHS[Number(parts[2]) - 1] + " " + parts[1];
  }

  // --- the links: the demo when there is one, the code always ------------------------------

  function links() {
    var video = text(F.video_url);
    var repo = text(F.repo_url);
    var action = byId("bar-action");
    var code = byId("close-code");

    if (repo) {
      action.href = repo;
      code.href = repo;
    }
    if (video) {
      var notice = byId("notice-video");
      notice.href = video;
      notice.hidden = false;
      action.href = video;
      action.textContent = "Watch the demo";
      byId("close-video").href = video;
      byId("close-video-item").hidden = false;
    }

    var names = list(F.team).map(function (one) { return text(one && one.name ? one.name : one); }).filter(Boolean);
    if (names.length) {
      var team = byId("team");
      team.textContent = "Team: " + names.join(", ") + ".";
      team.hidden = false;
    }
  }

  // --- the hero recording -----------------------------------------------------------------

  function hero() {
    var video = byId("hero-video");
    var button = byId("hero-pause");
    if (!video || !button) return;

    function show() {
      button.classList.toggle("is-paused", video.paused);
      button.setAttribute("aria-label", video.paused ? "Play the recording" : "Pause the recording");
    }
    ["play", "playing", "pause"].forEach(function (name) {
      video.addEventListener(name, show);
    });
    show();
    button.hidden = false;
    // No file of the recording can be played: the still picture stays, and the button goes.
    var sources = video.querySelectorAll("source");
    if (sources.length) {
      sources[sources.length - 1].addEventListener("error", function () { button.hidden = true; });
    }

    button.addEventListener("click", function () {
      if (video.paused) {
        var started = video.play();
        if (started && started.catch) started.catch(function () {});
      } else {
        video.pause();
      }
    });
    reduce.addEventListener("change", function () {
      if (reduce.matches) video.pause();
    });
  }

  // --- the statement: lit word by word as it is scrolled ------------------------------------

  function statement() {
    var node = byId("statement");
    if (!node) return;
    var words = text(node.textContent).split(/\s+/);
    var spans = [];
    node.textContent = "";
    words.forEach(function (word, i) {
      var span = el("span", "w", word);
      spans.push(span);
      node.appendChild(span);
      if (i < words.length - 1) node.appendChild(document.createTextNode(" "));
    });

    var waiting = false;
    function light() {
      waiting = false;
      if (reduce.matches) {
        node.classList.remove("is-reveal");
        return;
      }
      // From the first word, when the top is at 85 % of the window's height, to the last,
      // when the bottom is at 45 %. Measured before a class is set, so that the words are
      // not seen unlit for a moment when the page opens with the statement in view.
      var box = node.getBoundingClientRect();
      var height = window.innerHeight;
      var done = (height * 0.85 - box.top) / (box.height + height * 0.4);
      var lit = Math.round(Math.max(0, Math.min(1, done)) * spans.length);
      node.classList.add("is-reveal");
      spans.forEach(function (span, i) { span.classList.toggle("is-lit", i < lit); });
    }
    function ask() {
      if (waiting) return;
      waiting = true;
      window.requestAnimationFrame(light);
    }
    window.addEventListener("scroll", ask, { passive: true });
    window.addEventListener("resize", ask);
    reduce.addEventListener("change", ask);
    light();
    // The words change colour softly only from the second frame on: the first is as it is.
    window.requestAnimationFrame(function () {
      window.requestAnimationFrame(function () { node.classList.add("is-live"); });
    });
  }

  // --- the mission --------------------------------------------------------------------------

  // A caption is set in capitals. A unit after a number (m, ms, s) keeps its own case:
  // "300 MS" would not say milliseconds.
  var UNIT = new RegExp("(\\d\\s?)(" + UNITS + ")(?![A-Za-z0-9])", "g");

  function caption(node, words) {
    var from = 0;
    var found;
    UNIT.lastIndex = 0;
    while ((found = UNIT.exec(words))) {
      var at = found.index + found[1].length;
      node.appendChild(document.createTextNode(words.slice(from, at)));
      node.appendChild(el("span", "unit", found[2]));
      from = at + found[2].length;
    }
    node.appendChild(document.createTextNode(words.slice(from)));
    return node;
  }

  function two(n) { return n < 10 ? "0" + n : String(n); }

  function mission() {
    var host = byId("mission-list");
    var steps = list(F.mission);
    steps.forEach(function (step, i) {
      var state = STATES[step.state] ? step.state : "none";
      var panel = el("article", "panel");
      var inside = el("div", "panel__in wrap");

      // The word is the panel's heading. It is first for a reader and last for the eye.
      inside.appendChild(el("h3", "panel__word", text(step.word)));

      var meta = el("div", "panel__meta caps");
      meta.appendChild(el("p", "panel__no", two(i + 1) + " / " + two(steps.length)));
      var says = el("p", "panel__state");
      says.appendChild(lamp(state));
      says.appendChild(el("span", "", STATES[state].words));
      meta.appendChild(says);
      inside.appendChild(meta);

      var figure = el("figure", "panel__art");
      for (var tick = 0; tick < 4; tick += 1) {
        figure.appendChild(el("i")).setAttribute("aria-hidden", "true");
      }
      var art = text(step.art);
      if (art) {
        var img = el("img");
        img.alt = ART[art] || "Line drawing: " + text(step.word).toLowerCase() + ".";
        img.decoding = "async";
        // The drawing may not be made yet. Without it the panel keeps its shape.
        img.addEventListener("error", function () { img.remove(); });
        img.src = "art/" + art;
        figure.appendChild(img);
      }
      // A photograph, when state.js names one (`photo`, a path beside index.html): it stands
      // beside the drawing under a green lamp and its mark. Without the key, or when the
      // file does not load, the panel is as it is without it.
      var photo = text(step.photo);
      if (photo) {
        var shot = el("figure", "panel__photo");
        var picture = el("img");
        picture.alt = text(step.photo_alt) || "Photograph: " + text(step.word).toLowerCase() + ".";
        picture.decoding = "async";
        picture.loading = "lazy";
        var mark = el("figcaption", "caps");
        mark.appendChild(lamp("real"));
        mark.appendChild(el("span", "", text(step.photo_mark) || "Real robot"));
        shot.appendChild(picture);
        shot.appendChild(mark);
        picture.addEventListener("error", function () {
          shot.remove();
          figure.classList.remove("has-photo");
        });
        picture.src = photo;
        figure.classList.add("has-photo");
        figure.appendChild(shot);
      }
      inside.appendChild(figure);

      inside.appendChild(el("p", "panel__line", prose(step.line)));

      var specs = el("ul", "panel__specs caps");
      list(step.specs).forEach(function (spec) {
        var item = el("li");
        item.appendChild(caption(el("span"), prose(spec)));
        specs.appendChild(item);
      });
      inside.appendChild(specs);

      panel.appendChild(inside);
      host.appendChild(panel);
    });
  }

  // --- the partners -------------------------------------------------------------------------

  // A source is shown as it is written. In it, a file's path becomes a link to that file on
  // GitHub ("docs/PLAN.md:63" to its line 63), and "pull request #33", "issue #12" and
  // "CI run 123" a link to that page.
  var REF = /(pull request|issue|CI run)\s+#?(\d+)|((?:[\w.\-]+\/)+[\w\-]+(?:\.[\w\-]+)+|[\w\-]+\.(?:md|py|js|json|ya?ml|toml|html|css|txt|sh|swift))(?::(\d+)(?:-(\d+))?)?/gi;
  var MORE = /^(,\s*)(\d+)(?:-(\d+))?(?![\w#])/; // ", 296-298": more lines of the same file
  var PAGES = { "pull request": "/pull/", "issue": "/issues/", "ci run": "/actions/runs/" };

  // The lines of a source are those of one commit: state.js names it in `checked_at`. A link to
  // that commit does not move when the file changes. Without the key the link goes to main.
  function checkedAt() {
    var at = text(F.checked_at);
    return /^[\w.\-]+$/.test(at) ? at : "main";
  }

  function fileLink(repo, path, first, last, words) {
    var link = el("a");
    // ":85-87" is not broken at its hyphen at a line's end.
    var cut = words.lastIndexOf(":");
    if (first && cut > 0) {
      link.appendChild(document.createTextNode(words.slice(0, cut)));
      link.appendChild(el("span", "nb", words.slice(cut)));
    } else {
      link.textContent = words;
    }
    // GitHub shows a Markdown file as a page; its lines are numbered in the plain view.
    link.href = repo + "/blob/" + checkedAt() + "/" + path +
      (first && /\.md$/i.test(path) ? "?plain=1" : "") +
      (first ? "#L" + first + (last ? "-L" + last : "") : "");
    return link;
  }

  // The words of a source between its links. A date with its time is kept on one line.
  var WHEN = /\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?: UTC)?)?/g;

  function plain(node, words) {
    var from = 0;
    var found;
    WHEN.lastIndex = 0;
    while ((found = WHEN.exec(words))) {
      node.appendChild(document.createTextNode(words.slice(from, found.index)));
      node.appendChild(el("span", "nb", found[0]));
      from = found.index + found[0].length;
    }
    node.appendChild(document.createTextNode(words.slice(from)));
  }

  function source(words) {
    var node = el("p", "source");
    var repo = text(F.repo_url).replace(/\/+$/, "");
    var from = 0;
    var found;
    node.appendChild(document.createTextNode("Source: "));
    if (!repo) {
      plain(node, words);
      return node;
    }
    REF.lastIndex = 0;
    while ((found = REF.exec(words))) {
      plain(node, words.slice(from, found.index));
      from = found.index + found[0].length;
      if (!found[3]) {
        var page = el("a", "", found[0]);
        page.href = repo + PAGES[found[1].toLowerCase()] + found[2];
        node.appendChild(page);
        continue;
      }
      node.appendChild(fileLink(repo, found[3], found[4], found[5], found[0]));
      var more;
      while (found[4] && (more = MORE.exec(words.slice(from)))) {
        node.appendChild(document.createTextNode(more[1]));
        // "304-315" is short, and it is not broken at its hyphen.
        node.appendChild(fileLink(repo, found[3], more[2], more[3], more[0].slice(more[1].length))).className = "nb";
        from += more[0].length;
      }
      REF.lastIndex = from;
    }
    plain(node, words.slice(from));
    return node;
  }

  // What opens on a press: a native <details>, so it works with a key and without a script
  // of ours. `head` is what is always seen, `body` what the press shows.
  function more(className, head, body, open) {
    var node = el("details", className);
    var summary = el("summary");
    summary.appendChild(head);
    node.appendChild(summary);
    node.appendChild(body);
    node.open = !!open;
    return node;
  }

  function byState(a, b) {
    var first = ORDER.indexOf(a.state);
    var second = ORDER.indexOf(b.state);
    return (first < 0 ? ORDER.length : first) - (second < 0 ? ORDER.length : second);
  }

  function partners() {
    var host = byId("partners-list");
    var all = list(F.partners);
    if (!all.length) return;
    var real = all.filter(function (one) { return one.state === "real"; }).length;
    var count = byId("partners-count");
    count.textContent = real + " of " + all.length + " run against the live service today.";
    count.hidden = false;

    // Real first, then bench, then not built. Inside a state the order of state.js is kept.
    all.map(function (one, i) { return { one: one, i: i }; })
      .sort(function (a, b) { return byState(a.one, b.one) || a.i - b.i; })
      .forEach(function (entry, i) {
        var one = entry.one;
        var state = STATES[one.state] ? one.state : "none";
        var row = el("li", "index__row");

        var name = el("div", "index__name");
        name.appendChild(el("h3", "", text(one.name)));
        if (text(one.challenge)) name.appendChild(el("p", "", text(one.challenge)));
        row.appendChild(name);

        // Always seen: the lamp and the state. On a press: what the partner does, the
        // evidence and the source. A real partner's row is open from the start.
        var line = el("span", "index__lamp");
        line.appendChild(lamp(state));
        line.appendChild(el("span", "sr", text(one.name) + ": ")); // read out, not shown: whose row it is
        line.appendChild(el("span", "", text(one.state_text) || STATES[state].words));

        var body = el("div", "index__body");
        var what = el("div", "index__what");
        what.appendChild(el("p", "index__role", prose(one.role)));
        if (text(one.evidence)) what.appendChild(el("p", "index__evidence", prose(one.evidence)));
        body.appendChild(what);
        if (text(one.source)) body.appendChild(source(text(one.source)));
        row.appendChild(more("more index__more", line, body, state === "real"));

        var number = el("p", "index__no", "/0." + (i + 1));
        number.setAttribute("aria-hidden", "true"); // the list is numbered already
        row.appendChild(number);

        host.appendChild(row);
      });
  }

  // --- the evidence ---------------------------------------------------------------------------

  function evidence() {
    var row = byId("evidence-row");
    var track = byId("evidence-list");
    var toggle = byId("evidence-toggle");
    var all = list(F.evidence);
    if (!all.length) return;

    var cards = all.map(function (one) {
      var where = WHERE[one.where] || { words: text(one.where), state: "bench" };
      var card = el("li", "card");
      var value = el("p", "card__value");
      value.appendChild(el("span", "card__number", text(one.value)));
      if (text(one.unit)) {
        value.appendChild(document.createTextNode(" "));
        value.appendChild(el("span", "card__unit", text(one.unit)));
      }
      card.appendChild(value);
      card.appendChild(el("p", "card__what", prose(one.what)));
      if (text(one.source)) card.appendChild(source(text(one.source)));
      var measured = el("p", "card__where");
      measured.appendChild(lamp(where.state));
      // The words and the day are one block beside the lamp: the day goes under the words
      // when the card is narrow, not under the lamp.
      var says = el("span", "card__says");
      says.appendChild(el("b", "", "Measured " + where.words));
      if (text(one.when)) says.appendChild(el("span", "", day(one.when)));
      measured.appendChild(says);
      card.appendChild(measured);
      track.appendChild(card);
      return card;
    });
    // A second copy makes the row endless. It is for the eye only.
    cards.forEach(function (card) {
      var copy = card.cloneNode(true);
      copy.classList.add("is-copy");
      copy.setAttribute("aria-hidden", "true");
      Array.prototype.forEach.call(copy.querySelectorAll("a"), function (link) { link.tabIndex = -1; });
      track.appendChild(copy);
    });

    var asked = false; // "Show all" was pressed
    function set() {
      row.classList.remove("is-still");
      var half = track.scrollWidth / 2;
      // Too few measurements to fill the window twice: the row would show a hole.
      var short = half < window.innerWidth;
      var still = asked || short || reduce.matches;
      row.classList.toggle("is-still", still);
      toggle.hidden = short || reduce.matches;
      toggle.textContent = asked ? "Show as a row" : "Show all";
      toggle.setAttribute("aria-pressed", asked ? "true" : "false");
      if (still) row.removeAttribute("tabindex");
      else row.setAttribute("tabindex", "0");
      track.style.setProperty("--dur", Math.max(30, Math.round(half / 34)) + "s"); // 34 px a second
    }
    toggle.addEventListener("click", function () {
      asked = !asked;
      set();
    });
    var waiting = 0;
    window.addEventListener("resize", function () {
      window.clearTimeout(waiting);
      waiting = window.setTimeout(set, 150);
    });
    reduce.addEventListener("change", set);
    set();
  }

  // --- what works today -------------------------------------------------------------------------

  function works() {
    var host = byId("works");
    var all = list(F.works);
    var updated = text(F.updated);
    if (updated) {
      var sub = byId("today-sub");
      sub.appendChild(document.createTextNode("The state on "));
      var time = el("time", "", day(updated));
      time.dateTime = updated;
      sub.appendChild(time);
      sub.appendChild(document.createTextNode("."));
      sub.hidden = false;
    }
    ORDER.forEach(function (group) {
      var mine = all.filter(function (one) { return one.group === group; });
      if (!mine.length) return;
      var block = el("div", "state");
      var head = el("h3");
      head.appendChild(lamp(group));
      head.appendChild(el("span", "", GROUPS[group]));
      block.appendChild(head);
      var items = el("ul");
      mine.forEach(function (one) {
        var item = el("li");
        var title = el("strong", "", text(one.title));
        if (text(one.detail) || text(one.source)) {
          var body = el("div", "state__body");
          if (text(one.detail)) body.appendChild(el("p", "", prose(one.detail)));
          if (text(one.source)) body.appendChild(source(text(one.source)));
          item.appendChild(more("more state__more", title, body, false));
        } else {
          item.appendChild(title);
        }
        items.appendChild(item);
      });
      block.appendChild(items);
      host.appendChild(block);
    });

    // One button opens every row of the list, and closes them again.
    var toggle = byId("works-toggle");
    var rows = host.querySelectorAll("details");
    if (toggle && rows.length) {
      var label = function () {
        var open = Array.prototype.every.call(rows, function (row) { return row.open; });
        toggle.textContent = open ? "Close all" : "Open all";
        return open;
      };
      toggle.addEventListener("click", function () {
        var open = !label();
        Array.prototype.forEach.call(rows, function (row) { row.open = open; });
        label();
      });
      Array.prototype.forEach.call(rows, function (row) { row.addEventListener("toggle", label); });
      label();
      toggle.hidden = false;
    }
  }

  // On paper nothing can be pressed: every row is open while the page is printed.
  function paper() {
    var closed = [];
    window.addEventListener("beforeprint", function () {
      closed = Array.prototype.filter.call(document.querySelectorAll("details"), function (row) { return !row.open; });
      closed.forEach(function (row) { row.open = true; });
    });
    window.addEventListener("afterprint", function () {
      closed.forEach(function (row) { row.open = false; });
      closed = [];
    });
  }


  // --- the points' screens: a click opens one large, grown from where it sits ---------------

  function screens() {
    // Every screen that opens large: the four points' and the application's. The arrows step
    // through the screens of the set the open one belongs to (its list), not across sets.
    var all = Array.prototype.slice.call(document.querySelectorAll(".points__open, .gallery__open"));
    var viewer = byId("viewer");
    if (!all.length || !viewer) return;
    var img = byId("viewer-img"), num = byId("viewer-n"), name = byId("viewer-name");
    var buttons = all, at = -1, opener = null, busy = false;
    var EASE = "cubic-bezier(.2, .8, .2, 1)", MS = 460;

    function setOf(button) {
      var list = button.closest("ol, ul");
      return all.filter(function (b) { return b.closest("ol, ul") === list; });
    }
    // The caption: the button's own data-n and data-name, or else its point's number and name.
    function shown(i) {
      var b = buttons[i], li = b.closest("li");
      img.src = b.getAttribute("data-large");
      img.alt = b.querySelector("img").alt;
      num.textContent = b.getAttribute("data-n") || li.querySelector(".points__n").textContent;
      name.textContent = b.getAttribute("data-name") || li.querySelector(".points__name").textContent;
      at = i;
    }
    // The large picture's box, grown from (or shrunk to) the small one's: one transform, no layout.
    function from(button) {
      var a = button.querySelector("img").getBoundingClientRect(), b = img.getBoundingClientRect();
      if (!b.width || !a.width) return "none";
      var s = a.width / b.width;
      var dx = a.left + a.width / 2 - (b.left + b.width / 2), dy = a.top + a.height / 2 - (b.top + b.height / 2);
      return "translate(" + dx + "px," + dy + "px) scale(" + s + ")";
    }
    function animate(node, frames, done) {
      if (reduce.matches || !node.animate) { if (done) done(); return; }
      var run = node.animate(frames, { duration: MS, easing: EASE });
      run.onfinish = function () { if (done) done(); };
    }

    function open(button) {
      if (busy) return;
      opener = button;
      buttons = setOf(button);
      shown(buttons.indexOf(button));
      viewer.hidden = false;
      document.documentElement.classList.add("has-viewer");
      var grow = function () {
        animate(img, [{ transform: from(opener), opacity: 0.6 }, { transform: "none", opacity: 1 }]);
        animate(viewer, [{ backgroundColor: "rgba(16, 17, 18, 0)" }, { backgroundColor: "rgba(16, 17, 18, .92)" }]);
      };
      if (img.complete && img.naturalWidth) grow(); else img.onload = function () { img.onload = null; grow(); };
      byId("viewer-close").focus({ preventScroll: true });
    }
    function close() {
      if (viewer.hidden || busy) return;
      busy = true;
      var back = buttons[at];
      var end = function () {
        viewer.hidden = true; busy = false;
        document.documentElement.classList.remove("has-viewer");
        if (back) back.focus({ preventScroll: true });
      };
      animate(viewer, [{ backgroundColor: "rgba(16, 17, 18, .92)" }, { backgroundColor: "rgba(16, 17, 18, 0)" }]);
      animate(img, [{ transform: "none", opacity: 1 }, { transform: from(back), opacity: 0.6 }], end);
      if (reduce.matches || !img.animate) end();
    }
    function step(by) {
      if (viewer.hidden || busy) return;
      var next = (at + by + buttons.length) % buttons.length;
      animate(img, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(" + (-by * 24) + "px)" }], function () {
        shown(next);
        var show = function () { animate(img, [{ opacity: 0, transform: "translateX(" + (by * 24) + "px)" }, { opacity: 1, transform: "none" }]); };
        if (img.complete && img.naturalWidth) show(); else img.onload = function () { img.onload = null; show(); };
      });
      if (reduce.matches || !img.animate) shown(next);
    }

    all.forEach(function (b) {
      b.addEventListener("click", function () { open(b); });
      // Ready before the click: the large picture is asked for when the pointer comes near.
      b.addEventListener("pointerenter", function () { var p = new Image(); p.src = b.getAttribute("data-large"); }, { once: true });
    });
    byId("viewer-close").addEventListener("click", close);
    byId("viewer-prev").addEventListener("click", function () { step(-1); });
    byId("viewer-next").addEventListener("click", function () { step(1); });
    viewer.addEventListener("click", function (e) { if (e.target === viewer || e.target.classList.contains("viewer__frame")) close(); });
    document.addEventListener("keydown", function (e) {
      if (viewer.hidden) return;
      if (e.key === "Escape") { e.preventDefault(); close(); }
      else if (e.key === "ArrowRight") { e.preventDefault(); step(1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); step(-1); }
      else if (e.key === "Tab") { // the focus stays in the viewer
        var keys = [byId("viewer-close"), byId("viewer-prev"), byId("viewer-next")];
        var i = keys.indexOf(document.activeElement);
        e.preventDefault();
        keys[(i + (e.shiftKey ? keys.length - 1 : 1)) % keys.length].focus();
      }
    });
    // A swipe on a phone steps too.
    var x0 = null;
    viewer.addEventListener("touchstart", function (e) { x0 = e.touches[0].clientX; }, { passive: true });
    viewer.addEventListener("touchend", function (e) {
      if (x0 === null) return;
      var dx = e.changedTouches[0].clientX - x0; x0 = null;
      if (Math.abs(dx) > 48) step(dx < 0 ? 1 : -1);
    });
  }

  // One part that fails must not take the others with it.
  [links, hero, statement, screens, partners, paper].forEach(function (part) {
    try {
      part();
    } catch (error) {
      if (window.console) window.console.error("florian.js: " + part.name + " failed", error);
    }
  });
})();
