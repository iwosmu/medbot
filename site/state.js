// What the landing page says about the project: every fact on the page is here and nowhere
// else, so the page can be brought up to date until the submission closes.
//
// The rule (docs/SIDE_CHALLENGES.md): never present a fixture as live hardware data.
// - Each entry has a `source`, one or more parts separated by "; ". A part is
//   "path:line" or "path:line-line" (a file of this repo at the commit `checked_at`),
//   "pull request #N", "issue #N, ..." with the comment's time in UTC, or "CI run N".
//   An entry with no source that somebody opened does not go on the page.
// - state / group: "real"  = seen on the real robot, the real phone or the live service
//                  "bench" = built, and tried only against a stand-in, a fixture or in simulation
//                  "none"  = not built
// - where: "robot" | "phone" | "service" | "bench" | "simulation"
// - Numbers are rounded as their source rounds them. Where the source says "about", so
//   does the entry.
//
// Checked line by line on 2026-11-28, 23:13, against origin/main at f4a4c48 (`checked_at`),
// issues #10, #12 and #31, and pull requests #28, #33 and #35 to #41, all merged. Every line
// number is that commit's. Real partner technologies today: 3 (Gemini, Gradium, Aikido). The
// hackathon asks for 4. Pull request #38 put code for Vonage, Tavily and ClickHouse on main,
// behind --fleet. Its tests use stand-ins, and no source says a call against one of those
// live services was seen: they are "bench", not "real".
// The CI run on main at that commit is red: one test failed and semgrep stopped on one new
// finding (CI run 46194867429). The card "0 findings of high or medium severity" is left out
// until main is green again; its source was docs/security.md:47-55.

window.FLORIAN = {
  updated: "2026-11-28",
  checked_at: "f4a4c480dd2227e6b3a4ec8b1f00f20e249e4d48", // the origin/main commit the sources' lines are of
  video_url: "", // the 2-minute demo; while empty the page shows no "Watch the demo" link
  repo_url: "https://github.com/iwosmu/medbot",
  team: [], // names for the foot of the page; while empty the line is left out

  // The mission in four panels. `art` is a file in site/art/.
  mission: [
    {
      word: "Scan",
      line: "An iPhone scans the space with its LiDAR. One press sends the scan, and the operator has a map.",
      specs: ["First scan, 3d Scanner App: 21.66 M points", "25 × 23 m, 211 m² of floor", "Our app: 45 s scan, a map 4.3 s after Send"],
      art: "plan.svg",
      state: "real",
    },
    {
      word: "Go in",
      line: "An operator drives Cerber from a laptop and watches its camera. With the watchdog running, the robot stops by itself when the link drops.",
      specs: ["Camera and driving seen on Cerber", "Stood still about 0.4 s after a staged cut", "9 stops on 9 real link breaks"],
      art: "cerber.svg",
      state: "real",
    },
    {
      word: "Find",
      line: "The camera finds a person, a model gives a first assessment, and the operator talks to them: the words come up as text.",
      specs: ["Gemini: 36 of 36 on staged cases", "Gradium: four turns as text, synthetic voices", "On a laptop, not the robot's camera"],
      art: "voice.svg",
      state: "bench",
    },
    {
      word: "Hand over",
      line: "The medic sees the map with its tags and what was said. The assessment does not reach the panel yet.",
      specs: ["Incident tags on the 3D map", "A mission log kept on disk", "A tag marks where the robot stood"],
      art: "panel.svg",
      state: "bench",
    },
  ],

  // The six partner side challenges of Big Berlin Hack. The page lists the real ones first.
  // The challenge names are the event page's (hackathons.techeurope.io, read 2026-11-28).
  partners: [
    {
      id: "gemini",
      name: "Gemini",
      challenge: "Best use of Gemini",
      role: "Gives a first, structured assessment of a person's state from pictures of a video, and words the robot's lines in the voice link.",
      state: "real",
      state_text: "Live API, on the laptop",
      evidence: "On six staged cases Gemini 4 Hydrogen matched 36 of 36 findings, in 14 s on average, not yet on the operator's page; in the voice link a small Gemini model gave the robot's next line in 0.6 to 0.9 s in nine of eleven tries.",
      source: "assess/README.md:18-21; assess/README.md:249-253; assess/README.md:297-308; assess/README.md:427-432; README.md:655-657; README.md:671-676; pull request #39",
    },
    {
      id: "gradium",
      name: "Gradium",
      challenge: "Best use of voice with Gradium",
      role: "Turns the rescue interview into text on the operator's panel as it is spoken, and speaks the robot's lines.",
      state: "real",
      state_text: "Live service, in the panel",
      evidence: "With synthetic voices, four turns came up word for word but for capitals and commas, and a 150 s stream lost no packet; its voice spoke the robot's lines to a synthetic person on a stand-in phone, and once to a person.",
      source: "README.md:535-545; pull request #33; README.md:655-664; README.md:679-694; pull request #39",
    },
    {
      id: "aikido",
      name: "Aikido",
      challenge: "Most Secure Build",
      role: "Scans the repository. We fixed what it found.",
      state: "real",
      state_text: "Connected to the repository",
      evidence: "Its scans of the repository gave findings on 28 and 29 November 2026, among them 1 high and 1 medium on the first pass; each has a fix in the repo.",
      source: "docs/security.md:51; docs/security.md:66-71; docs/security.md:116-117; docs/SIDE_CHALLENGES.md:9; .github/workflows/aikido.yml:34-38; CI run 46194867473",
    },
    {
      id: "tavily",
      name: "Tavily",
      challenge: "Best use of Tavily",
      role: "Looks up the venue for the medic: visitor access, the day's programme, public notices, each with its source.",
      state: "real",
      state_text: "Live service, in the medic workspace",
      evidence: "In a signed-in session with simulated robots, Tavily returned five public sources for the venue, and the handoff brief cited them; the tests use simulated transports.",
      source: "pull request #72, Live checks; pull request #38; docs/FLEET_SETUP.md; src/medbot/fleet_partners.py",
    },
    {
      id: "clickhouse",
      name: "ClickHouse",
      challenge: "Best Build on ClickHouse",
      role: "Keeps every mission event, for the timeline and the review in the medic workspace.",
      state: "real",
      state_text: "Live service, in the medic workspace",
      evidence: "Events go to a local spool and on to ClickHouse Cloud; in a signed-in session with simulated robots, ClickHouse Cloud returned that mission's venue and verification events for the Mission events view.",
      source: "pull request #72, Live checks; pull request #38; docs/FLEET_EVENTS.md; scripts/check_fleet_clickhouse.py",
    },
    {
      id: "vonage",
      name: "Vonage",
      challenge: "Lock It Down with 2FA",
      role: "Sends the medic a code by SMS at sign-in, and a second one for each robot.",
      state: "real",
      state_text: "Live service, at sign-in",
      evidence: "Behind --fleet: a password and a Vonage Verify code, then a code for each robot. The team signed in with a real SMS code on 29 November 2026; the tests use stand-in SMS inboxes.",
      source: "the team's own sign-in, 2026-11-29; pull request #38; docs/PLAN.md:74; docs/FLEET_SETUP.md:3-10; docs/FLEET_SETUP.md:155; src/medbot/fleet_auth.py:105-172",
    },
  ],

  // Measurements. `value` and `unit` are set large; `what` says what was measured.
  evidence: [
    { value: "about 0.4", unit: "s", what: "from a staged link cut until Cerber stood still, 5 cm past the cut", where: "robot", when: "2026-11-28", source: "docs/PLAN.md:63; onboard/README.md:7-10" },
    { value: "9", unit: "stops", what: "by the watchdog on Cerber, one for each real link break in a range walk, each within 0.5 s", where: "robot", when: "2026-11-28", source: "onboard/remote/README.md:88; docs/PLAN.md:63" },
    { value: "18.4", unit: "m", what: "from the start, where the link over the guest wifi broke: a change of access point, not a weak signal", where: "robot", when: "2026-11-28", source: "onboard/remote/README.md:85-87; issue #31, comment 2026-11-28 20:18 UTC" },
    { value: "about 95", unit: "a second", what: "leg odometry readings from Cerber on the operator's pages", where: "robot", when: "2026-11-28", source: "onboard/remote/README.md:13-15; issue #10, table of 2026-11-28 20:29 UTC" },
    { value: "0.36", unit: "m", what: "from the start after a loop of about 147 m, the iPhone carried by hand", where: "phone", when: "2026-11-28", source: "phone/README.md:326-340; docs/PLAN.md:67" },
    { value: "4 of 6 466", unit: "poses", what: "lost on that walk, at 30 poses a second over Tailscale", where: "phone", when: "2026-11-28", source: "phone/README.md:333-334" },
    { value: "21.66 M", unit: "points", what: "in the first scan of the space, made on the iPhone with 3d Scanner App: 25 × 23 m, 211 m² of floor", where: "phone", when: "2026-11-28", source: "docs/mapping.md:206-208; docs/mapping.md:216-249; docs/PLAN.md:64" },
    { value: "4.3", unit: "s", what: "after a 45 s scan, from the press of Send in our app to a 9.3 × 13.6 m map; the phone taped on Cerber", where: "phone", when: "2026-11-28", source: "docs/mapping.md:521-526; issue #31, comment 2026-11-28 19:08 UTC" },
    { value: "36 of 36", unit: "findings", what: "matched by Gemini 4 Hydrogen on six staged cases; the accepted answers are the team's own reading", where: "service", when: "2026-11-28", source: "assess/README.md:249-251; assess/README.md:420-432" },
    { value: "14", unit: "s", what: "on average for one assessment with Gemini, 10 to 21 s", where: "service", when: "2026-11-28", source: "assess/README.md:250-251; assess/README.md:431" },
    { value: "150", unit: "s", what: "of sound streamed to Gradium on end with no packet lost, synthetic voices", where: "service", when: "2026-11-28", source: "README.md:535-545; pull request #33" },
    { value: "63", unit: "s", what: "on average to find the person on the real scan's map, in the 28 of 40 places it could reach; the plain nearest-first rule took 59 s", where: "simulation", when: "2026-11-28", source: "pull request #35; docs/autonomy.md:500-506" },
    { value: "1489", unit: "tests", what: "in the main project, none needs the robot; the last CI run on main passed 1459, skipped 29 and failed 1", where: "bench", when: "2026-11-28", source: "CI run 46194867429; .github/workflows/security.yml:22-40" },
  ],

  // What works today, in three groups.
  works: [
    { group: "real", title: "The robot's camera, live in the browser", detail: "Seen on Cerber: 1280 × 720 over WebRTC.", source: "docs/PLAN.md:59" },
    { group: "real", title: "Driving Cerber from the laptop", detail: "Hold a key to walk, let go to stop: Cerber stood up, walked and stopped, at up to 0.30 m/s.", source: "issue #10, table of 2026-11-28 20:29 UTC; README.md:197-198" },
    { group: "real", title: "A map from an iPhone LiDAR scan", detail: "The first real scan, 25 × 23 m, made with 3d Scanner App, is mapped and on the page; left and right are not checked against the room.", source: "docs/PLAN.md:64; docs/mapping.md:206-208; docs/mapping.md:216-249" },
    { group: "real", title: "The iPhone app that says where the robot is", detail: "On a real iPhone, by hand and taped on the walking Cerber, where it read about 20 % short over 2 m: one walk, measured in shoe lengths, not with a tape.", source: "docs/PLAN.md:67; docs/autonomy.md:190-195; issue #31, comment 2026-11-28 19:08 UTC" },
    { group: "real", title: "The robot stops by itself when the link is lost", detail: "The watchdog ran on the robot, started by hand; it does not start at boot yet.", source: "docs/PLAN.md:63; onboard/README.md:7-10" },
    { group: "real", title: "Cerber reached through the building's wifi", detail: "Camera and odometry came through the guest wifi and Tailscale in 35 to 110 ms, and the robot was driven through it within one access point's area.", source: "onboard/remote/README.md:13-19; onboard/remote/README.md:85-92" },
    { group: "real", title: "A first assessment of a person with Gemini", detail: "Against the live API, on staged test video on a laptop; not on the robot's camera.", source: "assess/README.md:12-21; assess/README.md:297-308" },
    { group: "real", title: "The interview as text with Gradium", detail: "Against the live service, with synthetic voices and one real voice on the operator's side; English only.", source: "pull request #33; README.md:519-520; README.md:535-545" },
    { group: "real", title: "The robot's lines, worded by Gemini and spoken by Gradium", detail: "Against both live services when the medic stops talking: with a synthetic person on a stand-in phone in a browser, and once with a person; the real phone has no sound yet.", source: "pull request #39; README.md:655-664; README.md:679-694; README.md:700-709" },
    { group: "bench", title: "The 3D operator panel with incident tags", detail: "The room is a real scan; the robot that walks on it is a simulation.", source: "README.md:251-271; README.md:314-316" },
    { group: "bench", title: "The voice link, and a tag where the robot stood", detail: "Seen in a browser with a test tone, a stand-in phone and the simulated robot; no person spoke through it.", source: "README.md:448-470; pull request #36" },
    { group: "bench", title: "Walking by itself to a point on the map", detail: "In simulation and against a stand-in robot; no real walk yet.", source: "docs/PLAN.md:66; README.md:94-105" },
    { group: "bench", title: "Walking back into coverage after a lost link", detail: "Tried once on Cerber with a staged cut: it went 35 % too far; the slower walk back in legs that fixes it is seen on the laptop, not yet on Cerber.", source: "docs/PLAN.md:72; README.md:56-63; pull request #37" },
    { group: "bench", title: "Exploring a building and finding a person", detail: "In simulation only.", source: "pull request #35; README.md:116-123" },
    { group: "bench", title: "A hub that opens the system to agents", detail: "On main since pull request #28: an MCP client listed and called its tools with a scoped token, on the laptop only.", source: "pull request #28; docs/ARCHITECTURE.md:590-593; README.md:133" },
    { group: "bench", title: "Venue research", detail: "Two parts on main, neither seen against Tavily: a hub plugin that answers from made-up data, and the fleet's Tavily client, tried with simulated transports.", source: "pull request #28; plugins/medbot-research/README.md:13-14; pull request #38; docs/FLEET_SETUP.md:61-66; docs/FLEET_SETUP.md:155" },
    { group: "bench", title: "The medic fleet: sign-in codes by SMS and a mission database", detail: "On main since pull request #38, off unless medbot starts with --fleet: Vonage codes at sign-in and for each robot, and events spooled for ClickHouse; tried with stand-in SMS inboxes and simulated transports only.", source: "pull request #38; README.md:137-141; docs/PLAN.md:74; docs/FLEET_SETUP.md:155" },
    { group: "none", title: "A limited control for a passer-by", detail: "Not started.", source: "docs/PLAN.md:75" },
  ],
};
