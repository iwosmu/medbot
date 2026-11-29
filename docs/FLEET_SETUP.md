# Run the medic fleet demo

## Off by default: `--fleet`

The medic fleet and its sign-in are **opt-in**. Plain `uv run medbot ...` works as it did before PR #38: the
drive page is at `/`, there is no sign-in, and every route that can move the robot checks Host and Origin
(the README). Only `uv run --env-file .env medbot --fleet ...` (or the preview launcher below, which passes
its own medic) turns on the fleet workspace at `/`, the sign-in, the robot verification, the partner services
and the event spool. `--fleet` refuses to start until `MEDBOT_MEDIC_USERNAME`, `MEDBOT_MEDIC_PASSWORD_HASH`,
`MEDBOT_MEDIC_PHONE`, `VONAGE_API_KEY` and `VONAGE_API_SECRET` are set (section 1).

With `--fleet` on, these rules hold (`tests/test_fleet_stops.py`):

- **A stop never waits for a sign-in.** `POST /api/stop`, `/api/walk/stop` and `/api/search/stop` need only
  the Host and Origin check, as without `--fleet`: they send the stop with no session and after the
  verification expired. The dead-man works as always.
- **Not yet true of every stop (review, 2026-11-28; fix in work, issue #3).** Three stop paths can be
  refused or dropped with `--fleet`: the panel's Stop or Space can go to the simulated twin while a real
  walk runs; `POST /api/fleet/<robot>/stop` sits behind the sign-in; a stop path with a trailing slash is
  refused. **Do not use `--fleet` with the real robot until the fix is merged.**
- **The drive page is `/console`** and needs Cerber 01's verification. The physical grant lasts 15 minutes.
  When it ends (expiry, **Release robot access**, sign-out), the drive socket closes with 4403 and the robot
  gets a stop if it moves; a stop or a command that comes after the end is not taken, the stop goes out. A
  real walk (`--allow-walk`) ends with its stop the same way. The page then says that robot access ended and
  how to get it back: verify Cerber 01 again in the fleet workspace, then open the console again. It does not
  reconnect by itself, because the server would refuse it.
- **Closing `/console` ends Cerber 01's verification**, and the robot stops if it moves. Leaving the console
  in the same tab does the same, also through its **3D panel** link. To keep the verification, open the 3D
  panel in a new tab (middle-click, or Cmd-click on a Mac). Then verify again for the next console.
- The 3D panel's **Stop** and **Space** always send the robot a stop (`POST /api/walk/stop`), together with the
  twin's stop and the real walk's. They do not depend on the page's verification or on which tab started a walk.
  The fleet's own stop of the real robot, `POST /api/fleet/cerber/stop`, is a stop route too. A stop path with
  a trailing slash (`/api/stop/`) passes as well; the server sends it on to the route.
- A real walk or a real search (`--allow-walk`) checks the verification before each leg and while it walks. A
  `stop` message on the walk socket is taken before that check, from any tab.
- What moves the robot or its twin (`/api/pose/...`, `/api/twin/...`, Stand / Sit, recovery, a search) needs
  the verification; every other route a signed-in medic. The hub's `/api/v1` and `/mcp/` keep their own
  scoped tokens and do not need the medic.

Not merged from PR #38, and why:

- **The planning-location selector inside `/panel`** (`fleet-panel.js`, and the panel's `api.js` and
  `menu/cerber.js` changes). It opened a third socket from the panel and gated the panel's Space-to-stop
  behind the verification; the panel's safety test (`tests/test_panel_safety.py`) forbids both. `/panel` is
  the station panel as before. The fleet workspace's own 3D preview, site scans and click-to-walk on the
  simulated robots (`fleet-scene.js`, `site-scan.js`, `site-walk.js`) are merged.
- **The per-process MediaMTX credential** (`video.py`, `mediamtx.yml`). It allowed only the camera path;
  the voice link (`phone-mic`, `phone-speaker`, and the interview's RTSP reads) would have lost its sound.
  MediaMTX keeps its loopback-only anonymous user, as before. PR #38's log redaction of camera URLs is merged.

Merged from PR #43, and still only with `--fleet`: the mission notebook, venue research (Tavily, Wikimedia
landmarks, the station's GPS fix), Gemini mission notes, handoffs and the final review, mission events in SQLite
with the ClickHouse export, the fleet workspace's camera and voice turns. With `--fleet` the mission log
(`/api/incidents`, `/api/events`), `/api/links`, `/api/search` and the call (`/voice/`, `/api/voice`) need
Cerber 01's verification, reads too. A probe after a walk back that a medic started stops when the verification
ends first. Stops stay as above.

Not merged from PR #43, and why:

- **The sign-in on main's own routes without `--fleet`**, and `/api/walk/stop` behind the verification: plain
  `medbot` has no sign-in, and a stop never waits for one.
- **The per-process MediaMTX credential for the call** (`video.py`, `voice/`, `voice/rtsp.py`, `voice/interview.py`).
  It allowed the camera, `phone-mic` and `phone-speaker`, not `phone-robot` ("Cerber talks by itself"), and it
  answered 503 whenever medbot had not started MediaMTX itself (`--no-video`, the phone's own MediaMTX). The call
  keeps main's loopback-only MediaMTX. With `--fleet` the call needs the verification to start; a call already open
  is not cut when the verification ends (PR #43 cut it; that needs the credential model).
- **The call card's changes in `/panel`**: the opt-in transcript box (off by default, so the transcript and
  "Cerber talks by itself" would stop unless ticked), the card shown only for a verified station site
  (`fleet-panel.js`), and the shared camera receiver in the card. The card is main's. The fleet workspace's camera
  uses the shared receiver (`camera-receiver.js`, `panel/voice/receiver.js`); the drive page keeps its own.
- **The panel's site selector** (`fleet-panel.js`, `main.js`, `menu/index.js`), as in PR #38's round.
- **The search bench through the sign-in** (`nav/bench_walk.py`): main's bench is kept.

The Mac preview runs three simulated robots. Each starts at its assigned place in the processed LiDAR map and has its own mission, movement history and robot-access check. The three Berlin pins identify public venues for research. The fleet workspace supports click-to-walk. **Station planning panel** opens a separate tab with a private copy of the example floor, 45 rooms and simulated exits. In the panel, open **Places** to inspect a route. This example represents a fictional station floor. Use **Control** in the fleet workspace to walk on a selected robot’s scan.

## Try the app on a Mac

For a rehearsal with configured cloud services and saved mission history, double-click [Open MedBot Rescue Drill.command](../Open%20MedBot%20Rescue%20Drill.command) in Finder. You can also run the launcher from Terminal.

```sh
"./Open MedBot Preview.command" --services
```

The launcher opens the fleet in your browser and prints the local URL in Terminal. It tries **http://127.0.0.1:8766/** first and picks a free port if needed. Sign in as `medic` with the temporary password printed in Terminal. Enter the first six-digit Terminal code to browse. Choose a robot and select **Send robot access code**. Enter the second Terminal code, then click a reachable spot on the floor. Select **Stop simulated walk** or switch locations to stop. Each robot needs its own verification once per medic session. You can return to any unlocked simulated robot after switching tabs, changing sites or refreshing the page. **Release robot access** locks that robot. Signing out or reaching the one-hour session limit locks all robots.

With `--services`, local events persist in `~/.local/state/medbot/preview.sqlite3` (under `$XDG_STATE_HOME` if set). The launcher loads configured partners from your environment or private `.env`. Double-clicking [Open MedBot Preview.command](../Open%20MedBot%20Preview.command) or running it without flags starts an offline rehearsal with a temporary database. Keep Terminal open while using the demo. Press Control-C there to stop it.

### Run a medic handoff

1. Sign in and select Cerber 01. Its site in the place catalog (`src/medbot/fleet_sites.py`) is a public example venue; it says nothing about where the physical robot stands. Open **Venue research** to fetch the organizer's published event listing and public visitor information. The medic can browse these sources after the first verification.
2. Verify Cerber 01 separately. In the station workspace the lower-right camera uses the existing station video feed. The hardware-free preview offers **Open local video** for recorded footage. Video selected from disk stays in the browser until the medic explicitly shares a still.
3. In **Handoff brief**, enter a short non-identifying observation or select **Use current video frame**. Confirm sharing and generate the brief. The draft distinguishes an operator's observation, visible details and public venue sources. Review the citations and approve the handoff for colleagues.
4. Use **Speak a command** or press **Option–V**. Try “show activity” or “open venue research.” Gradium transcribes the operator, and Gemini can interpret wording outside the built-in phrases. A movement proposal on a verified map simulator requires confirmation. The medic conducts the patient conversation directly through the station's human communication channel when available.
5. In **Handoff brief**, open the mission notebook. Enter the operational objective and a non-identifying account of what the medic heard. Include a selected camera frame only with permission. Save a note manually or opt into periodic notes while this robot is open. Notes distinguish the reported conversation outcome, selected camera evidence, published venue sources and robot telemetry.
6. In **Activity**, confirm sharing, then choose **Finish mission and generate review**. The review uses a snapshot of mission telemetry, the medic-approved handoff and the venue research. When ClickHouse is connected, it queries the same mission and robot there. The final assessment cites the sources behind its conclusion. If the team recorded no objective, the result is “unknown.” **Previous missions** opens saved reviews.

### Configure Tavily venue research

1. Sign in to the [Tavily dashboard](https://app.tavily.com/home) and copy your API key.
2. From the checkout, run `open -e .env` on a Mac. Add or replace `TAVILY_API_KEY=your-key-here` and save the file. The private configuration is ignored by Git.
3. Open **Venue research**. Select **Current station fix or assigned pin**, confirm sharing the location, and choose **Research this location**. The gateway identifies the venue from the coordinates, rounds them to three decimal places before external lookup, and requests fresh public sources. The result includes the location source, retrieval time, links, and a cited summary.
4. On the dates of a public event that an example venue publishes (listed in `src/medbot/fleet_calendar.py`), the calendar lookup checks that event's published programme. On other dates it checks the venue's event calendar for the selected Berlin day. When Tavily supplies the venue's references but not the event date, the app can read the organizer's public pages directly (`src/medbot/fleet_publisher.py`, no key). The result records which method verified the date and links to the evidence. Confirm attendance and on-site conditions with the people there.
5. The same refresh reads the campus’s published address, transport, step-free visitor access and contact details and searches for public access notices. The medic can use the listed contact to confirm a suitable meeting point with the people on site. The campus visitor guide remains available when a live lookup fails. [Official visitor information](https://campus.example/facts) · [Tavily API quickstart](https://docs.tavily.com/documentation/quickstart)
6. Switch robots and repeat to compare Example Campus (52.54100, 13.21300), Futurium (52.52410, 13.37430), and the Columbiadamm entrance to Tempelhofer Feld (52.48260, 13.40640). These three public points are in the local place catalog. Select **Enter public coordinates** to try a different location. Outside the catalog the app queries Wikimedia for nearby landmarks, shows uncertainty, and pauses if several places are plausible. A named listing supports the publisher’s schedule. A lookup with no dated match leaves the event unconfirmed. [Futurium calendar](https://futurium.de/en/events) · [Park calendar](https://www.tempelhoferfeld.de/entdecken-erleben/veranstaltungskalender/)

### Try live SMS with simulated robots

On a Mac, double-click [Open MedBot SMS.command](../Open%20MedBot%20SMS.command) in Finder. You can also run the launcher from this checkout in Terminal.

```sh
"./Open MedBot Preview.command" --sms --services
```

The launcher reads the medic’s enrolled phone and Vonage credentials from your private `.env`. If your secret is saved and the account key is missing, the Mac launcher opens the Vonage dashboard. Sign in, open **Settings → API Settings** and copy the public **API Key** from the account dropdown. Press **Return** in Terminal to let the launcher read it from the clipboard once for this run. You can also type the key at the hidden prompt. [Vonage API settings](https://developer.vonage.com/en/dashboard/control/api-settings)

When MedBot opens, enter the medic username and password shown in Terminal, or use your enrolled password if configured. Successful password entry requests a six-digit SMS code for the enrolled phone. Connecting to a robot requests a separate code. Both challenges use live Vonage Verify and consume account credit. You can omit `--sms` to deliver both codes in Terminal or omit `--services` to keep a temporary event history with the other providers offline.

### Load the real LiDAR scenes

The fleet opens the locally processed floor, walls and objects from `maps/reference/space.model.json`. The original iPhone capture covers one building. Cerber 01 starts in the overview, Cerber 02 in the east corridor and Cerber 03 in the south corridor. On a fresh checkout, download the release capture to Downloads. The launcher recognizes its original name, prepares the model and reuses it on later launches. [Project LiDAR release](https://github.com/iwosmu/medbot/releases/tag/scan-2026-11-28)

To prepare the reference model manually, run `uv run --locked --group localize python scripts/prepare_fleet_scan.py --model`. The fleet workspace displays the processed geometry without loading the raw points. If only an occupancy map is installed, the renderer can still show the floor layout. Drag to orbit and scroll to zoom. In the fleet workspace, focus the map and press **Home** to restore the selected robot’s starting view.

To give a robot its own capture, run the following command with its ID and capture path, then restart the gateway. Use `cerber`, `cerber-02`, or `cerber-03`. A station map supplied with `--map` takes precedence for Cerber 01. All maps are read from the local `maps/` directory or station map path and served to signed-in medics.

```sh
uv run --locked --group localize python scripts/prepare_fleet_scan.py /path/to/site.ply --model --output-dir maps/cerber-02
```

## 1. Enroll a medic

From the checkout containing this guide, run the following commands.

```sh
uv sync --locked
umask 077
cp -n .env.example .env
uv run python -m medbot.fleet_auth
```

Choose a unique password when prompted. Paste the resulting scrypt hash inside the single quotes in `.env`. Set `MEDBOT_MEDIC_USERNAME` and `MEDBOT_MEDIC_PHONE` to the enrolled medic’s username and international phone number (for example `+49…`). The server chooses the SMS destination from this file. Possessing an arbitrary phone cannot enroll a new medic.

Enable Vonage Verify v2 on the team’s account and set `VONAGE_API_KEY` and `VONAGE_API_SECRET` from the dashboard. For a trial account, register the destination as a permitted test number. A sponsor redemption code alone cannot authenticate a Verify request. Keep the laptop online for both SMS challenges. For a hardware demo on Cerber’s Wi-Fi, arrange a separate uplink that can reach the APIs. [Verify v2](https://developer.vonage.com/en/api/verify.v2) · [Vonage trial numbers](https://api.support.vonage.com/hc/en-us/articles/204014853-How-do-I-add-test-numbers-during-my-Vonage-API-trial)

## 2. Start and exercise the access boundary

```sh
uv run --env-file .env medbot --fleet --no-video
```

Open **http://127.0.0.1:8000**. For the first rehearsal choose **Cerber 02** or **Cerber 03**.

1. Enter the enrolled username and password. Enter the six-digit Vonage SMS code. The fleet page now exposes the three sites, their previews, public venue research, logistics handoffs and mission history.
2. Choose a site in the fleet workspace. Each venue shows its assigned capture or its camera view in the shared training scan. Drag its 3D preview to orbit or use the zoom buttons. The station's 3D panel (`/panel`) stays Cerber 01's own and has no site selector. Browsing needs no additional SMS.
3. Choose **Send robot access code** and enter the new code. On a simulated robot, click the floor to set a destination. Look in **Activity** for the goal, position and velocity samples, and the arrival or stop.
4. Release access or switch robots while a simulator walk is in progress. The walk stops and other verified simulators remain available in this session. Physical transport grants last up to 15 minutes. Individual codes last up to three minutes.
5. For physical controls, follow the [hardware setup](../README.md#run-with-cerber), start with `--fleet` and without `--no-video`, verify **Cerber 01** and open its operator console (`/console`). Do not do this with the real robot until the stop fix in section "Off by default" is merged. The stop routes named there do not wait for the sign-in; when the verification ends the console stops the robot and says how to verify again. The separate vendor controller remains available at the station. The web gateway protects its own remote-control and media entry points. Keep the underlying robot UDP/RTSP network restricted to the station.

## 3. Turn on the partner services

Set these values in `.env` and restart the gateway. Use newly issued server keys for any credentials previously shared in chat. The page never needs the values.

| Service | Configuration and demonstration |
| --- | --- |
| Tavily | Set `TAVILY_API_KEY` and open **Venue research**. Visitor information, calendar entries and public notices are searched from the resolved location, with links and excerpts. The three demo venues also use designated publishers and official calendars. [Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) |
| Gemini | Set `GEMINI_API_KEY`. The gateway tries `gemini-4-neon` first. If Google returns model-not-found (404) or unavailable (503), or Neon returns a completed draft with invalid evidence citations, it tries `gemini-4-hydrogen` once and keeps the working fallback until restart. Drafts and reviews record the model that answered. Credential, quota and blocked-content errors surface to the operator. |
| Gradium | Set `GRADIUM_API_KEY` and optionally `GRADIUM_VOICE_ID`. The microphone button takes a short operator command and sends it for transcription with consent. Read-back plays on the operator device. [Gradium documentation](https://docs.gradium.ai/) |
| ClickHouse | For an existing Cloud service, use [Connect MedBot ClickHouse.command](../Connect%20MedBot%20ClickHouse.command). It provisions the telemetry table and saves the dedicated application login after a write/readback check. Mission recording also works offline and replays pending events. See [Cloud and local setup, schema and queries](FLEET_EVENTS.md). |

To enable short drill recordings on the Cerber console, choose a private persistent directory for `MEDBOT_CLIPS_DIR`. With participant consent, the operator can save a ten-second video-only clip of the displayed feed. The file stays on the gateway under robot-scoped authorization. ClickHouse receives its identifier and measured metadata. A disabled camera, missing hardware or absent API key stays visible as unavailable.


To repeat the Gemini image drill, select Cerber 01 and open **Handoff brief**. Attach the [staged Gate A exercise image](../tests/fixtures/cerber-gate-a-drill.jpg) and add the operator observation “Marked Gate A is the rehearsal meeting point.” Confirm sharing and generate the draft. Check which statements cite the image and which cite the operator. Whether the door is unlocked requires a separate observation.


### Connect real position measurements

With the existing core tracking options, MedBot also monitors the upstream phone and robot providers. Use the original `--map`, `--phone-pose` and `--robot-odom` setup described in the [operator README](../README.md). Fresh and aligned robot odometry and phone ARKit observations retain separate source labels. Real tracking, dead reckoning and demo scans can use different coordinate frames. The same gateway correlates the native panel’s incident and planning events with Cerber’s current trial by mission ID. Do not interpret a simulated twin event as evidence that the physical robot moved.

An optional loopback-only HTTP input also accepts measurements from a station estimator. Set `MEDBOT_STATION_POSE_TOKEN` on the gateway and station reporter to the same randomly generated secret of at least 32 characters. Give the reporter the active Cerber 01 mission ID from the Activity tab. It can POST JSON to `/api/station/cerber/pose` with an `Authorization: Bearer …` header. Each sample contains `mission_id`, `frame` set to `gateway`, `measured_at` as a UTC RFC 3339 timestamp, and measured numeric `x`, `y`, and `z` in metres (z up). Send measurements in increasing timestamp order and within five seconds. The gateway returns HTTP 202 for accepted samples. The station credential can submit measurements only.

The fleet overview shows fresh physical measurements separately from the training scan. ClickHouse stores sample receipt time and age. Set `MEDBOT_RECORD_POSITION=1` to also persist the measured coordinates. With no active positioning source, Cerber 01 has no measured trace.

A station with a GNSS receiver can use the same loopback credential to submit WGS84 fixes to `POST /api/station/cerber/gps`. Send the current `mission_id`, UTC `measured_at`, numeric `latitude`, `longitude` and `accuracy_m`. A fix is fresh for two minutes. If none is fresh, the venue tab identifies the assigned public pin as its source. The preview uses assigned pins until you select a different public point.

## 4. Verify the build and submission

```sh
uv run --locked pytest
node --test tests/*.test.cjs tests/*.test.mjs
```

Tests use simulated transports and a local event spool. For the sponsor demo, also run a real SMS login and a second SMS for a different robot, open a returned Tavily source, listen to a Gradium turn, check a Gemini evidence ID against the timeline, and confirm the same mission ID in ClickHouse. A site’s mission starts when the gateway starts and ends at orderly shutdown.

The [Aikido push workflow](../.github/workflows/aikido.yml) scans each branch push after installation. A feature push scans the range ending at its new head. A push to the default branch runs a release scan for that revision. Generate the Aikido CI integration token and save it as the GitHub Actions repository secret `AIKIDO_CLIENT_API_KEY`. Missing configuration or an incomplete scan makes the job fail. [Aikido CI API](https://help.aikido.dev/pr-and-release-gating/cli-for-pr-and-release-gating/aikido-ci-api)

For pull requests, a GitHub organization owner can connect `iwosmu/medbot` in Aikido, install **Aikido PR Checks** for this repository, enable dependency, secrets, SAST and IaC scans, and require the resulting check in GitHub’s protected-branch settings. Open a pull request for each code branch so new commits get checked. Review the baseline and each PR result, fix genuine findings, rerun, and attach the final dashboard screenshot showing categories and remaining counts to the hackathon submission. This setup requires access to the team’s Aikido workspace. [GitHub PR gating](https://help.aikido.dev/pr-and-release-gating/github-ci-pr-gating-via-aikido-dashboard)
