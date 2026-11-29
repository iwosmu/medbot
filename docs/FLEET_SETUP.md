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

The Mac preview runs three simulated robots. The medic hub shows Cerber 01’s active station map, including the room and place layers used in its planning panel. The bundled map, `demo-floor`, is a fictional 45-room exercise. Cerber 02 and Cerber 03 show their assigned scan. Each robot has its own mission and access check. The hub lets the medic inspect the scene, research a venue and review the mission. Movement controls are in the selected robot’s planning panel.

## Try the app on a Mac

For a rehearsal with configured cloud services and saved mission history, double-click [Open MedBot Rescue Drill.command](../Open%20MedBot%20Rescue%20Drill.command) in Finder. You can also run the launcher from Terminal.

```sh
"./Open MedBot Preview.command" --services
```

To load a campus survey you already use in the station planner, pass its map YAML. Keep the map’s image, model and overlays beside it. Use a working copy if you want to keep the original annotations, since the planner saves place edits alongside the chosen map. This launcher always uses simulated robots.

```sh
"./Open MedBot Rescue Drill.command" --map "/path/to/campus map.yaml"
```

The launcher opens the fleet in your browser, usually at **http://127.0.0.1:8766/**. Sign in as `medic` with the temporary password and six-digit code shown in Terminal. Select a robot and open **Robot access → Send robot access code**. Enter the second Terminal code and choose **Open planning panel**. Click a reachable spot to walk in the simulation, or use the panel’s Stop control. The hub stays open for reporting. **Release robot access** locks that robot. Other simulated robot grants last until release, sign-out or the one-hour session limit.

With `--services`, local events persist in `~/.local/state/medbot/preview.sqlite3` (under `$XDG_STATE_HOME` if set). The launcher loads configured partners from your environment or private `.env`. Double-clicking [Open MedBot Preview.command](../Open%20MedBot%20Preview.command) or running it without flags starts an offline rehearsal with a temporary database. Keep Terminal open while using the demo. Press Control-C there to stop it.

In Cerber 01’s planning panel, open **Search → Explore the building**. The default searches the connected indoor floor. **Camera searched** shows how much of that floor the camera has seen. **Disconnected from start** gives the area of the other floor regions that the robot cannot enter from its dock. Select a time limit for a shorter exercise, or select **Stop** to end it. **Report JSON** includes the coverage and the reason the search ended.

### Run a medic handoff

For a complete fictional rehearsal, run the following from the repository. It requires FFmpeg on the command path and configured Tavily, Gemini, Gradium and ClickHouse credentials. It uses their live APIs and may consume account credits.

```sh
PYTHONPATH=src uv run --frozen python scripts/rehearse_fleet_mission.py --keep-open
```

The command starts a new simulation with Terminal verification, researches the assigned public GPS pin, places a participant on reachable floor near the dock and starts the existing timed building search. After the approach it saves a WebM replay of the robot’s sampled poses and sends the entire generated clip to Gemini for a visual review. The gateway saves the resulting observation, with the separately transcribed reply, in the medic’s notebook and handoff. The private run folder also contains the original WebM, a selected frame, the spoken check-in, the full video review, both mission notes, the rehearsal-approved handoff and the timestamped after-action report. The `exercise-checks.json` file compares the archived recording, voice exchange, arrival distance, handoff and database counts with the drill objective. It also preserves Gemini’s separate assessment. The simulated participant's reply is scripted and voiced by Gradium. Its transcript comes from speech recognition on that audio.

Open the URL printed in Terminal and select **Cerber 01 → Robot access** to verify the robot. In **Activity → After-action review**, expand **Mission timeline (UTC)** to see the stages and play the saved clip. **Mission database evidence** shows whether ClickHouse matched the local record at the review cutoff. Each invocation creates a new folder under `.tools/mission-runs/`; the folder keeps the exported evidence after the simulator closes. The gateway serves its own copy of the clip from the private preview clip directory for 24 hours. ClickHouse holds timestamps, telemetry and the recording ID. The gateway holds the media, transcript-derived notes and complete reports.

1. Sign in and select Cerber 01. The bundled simulation uses a labelled rehearsal pin at The Delta Campus, independent of the indoor scan. An imported floor has no automatic geographic assignment. Cerber 02 and Cerber 03 have assigned public venue pins for rehearsals.
2. Verify Cerber 01 separately. In the station workspace the lower-right camera uses the existing station video feed. The hardware-free preview offers **Open local video** for recorded footage. Video selected from disk stays in the browser until the medic explicitly shares a still.
3. In **Handoff brief**, enter a short non-identifying observation or select **Use current video frame**. Confirm sharing and generate the brief. The draft distinguishes an operator's observation, visible details and public venue sources. Review the citations and approve the handoff for colleagues.
4. Open the planning panel to move the simulator. Click a reachable spot on the floor to set its destination. In the verified Cerber 01 simulator, approach within three metres of a reported participant, then allow the fictional exchange to be shared and select **Run simulated check-in** to hear the scripted exchange. On the physical station, use the voice link below Cerber’s camera to talk with the person at the scene. [Patient voice link](../README.md#the-voice-link-a-card-on-the-panel)
5. In **Handoff brief**, open the mission notebook. Enter the operational objective and a non-identifying account of what the medic heard. Include a selected camera frame only with permission. Save a note manually or opt into periodic notes while this robot is open. Notes distinguish the reported conversation outcome, selected camera evidence, published venue sources and robot telemetry.
6. In **Activity**, confirm sharing, then choose **Finish mission and generate review**. The review uses a snapshot of mission telemetry, the medic-approved handoff and the venue research. When ClickHouse is connected, it queries the same mission and robot there. The final assessment cites the sources behind its conclusion. If the team recorded no objective, the result is “unknown.” **Previous missions** opens saved reviews.

### Configure Tavily venue research

1. Sign in to the [Tavily dashboard](https://app.tavily.com/home) and copy your API key.
2. From the checkout, run `open -e .env` on a Mac. Add or replace `TAVILY_API_KEY=your-key-here` and save the file. The private configuration is ignored by Git.
3. Open **Venue research** and select **Station fix or deployment pin**. If the station has no fix and your device is on site, choose **Use this device at the scene → Get this device’s location** and allow browser location access on localhost or HTTPS. If you are remote, select **Enter public coordinates** instead. Confirm sharing and choose **Research this location**. The gateway rounds coordinates to three decimals before external lookup. The result includes the location source, retrieval time, links and cited summary.
4. Check the organizer, event date and source links in the returned research. When an organizer page is available, the gateway can check it directly if the search excerpts have no matching date. A day with no verified listing is reported as unconfirmed.
5. To compare known public pins, select Futurium on Cerber 02 or Tempelhofer Feld on Cerber 03. Their venue pins are research inputs. The 3D scans carry their own names and coordinate frames. [Futurium calendar](https://futurium.de/en/events) · [Park calendar](https://www.tempelhoferfeld.de/entdecken-erleben/veranstaltungskalender/)
6. Choose **Enter public coordinates** to try another place. Outside the local catalog, the gateway looks up nearby public landmarks and reports uncertainty when multiple places are plausible.

### Try live SMS with simulated robots

On a Mac, double-click [Open MedBot SMS.command](../Open%20MedBot%20SMS.command) in Finder. You can also run the launcher from this checkout in Terminal.

```sh
"./Open MedBot Preview.command" --sms --services
```

The launcher reads the medic’s enrolled phone and Vonage credentials from your private `.env`. If your secret is saved and the account key is missing, the Mac launcher opens the Vonage dashboard. Sign in, open **Settings → API Settings** and copy the public **API Key** from the account dropdown. Press **Return** in Terminal to let the launcher read it from the clipboard once for this run. You can also type the key at the hidden prompt. [Vonage API settings](https://developer.vonage.com/en/dashboard/control/api-settings)

When MedBot opens, enter the medic username and password shown in Terminal, or use your enrolled password if configured. Successful password entry requests a six-digit SMS code for the enrolled phone. Connecting to a robot requests a separate code. Both challenges use live Vonage Verify and consume account credit. You can omit `--sms` to deliver both codes in Terminal or omit `--services` to keep a temporary event history with the other providers offline.

### Load the real LiDAR scenes

For the secondary simulations, the fleet and their planning panels share a processed scan. When site-specific scans are absent, both use `maps/reference/space.model.json`. The iPhone capture covers one building. Cerber 02 starts in its east corridor and Cerber 03 in its south corridor. To prepare the shared model on a new Mac checkout, put the release capture in Downloads and start the launcher. [Project LiDAR release](https://github.com/iwosmu/medbot/releases/tag/scan-2026-11-28)

To prepare the reference model manually, run `uv run --locked --group localize python scripts/prepare_fleet_scan.py --model`. The fleet workspace displays the processed geometry without loading the raw points. If only an occupancy map is installed, the renderer can still show the floor layout. Drag to orbit and scroll to zoom. In the fleet workspace, focus the map and press **Home** to restore the selected robot’s starting view.

To give Cerber 02 or Cerber 03 its own capture, run the following command with its ID and capture path, then restart the gateway. For Cerber 01, both views follow the map loaded by the station. The example launcher supplies the bundled exercise floor.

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
2. Choose a robot in the medic hub and drag its scene to orbit. Cerber 01 shows the station’s planning floor. Each secondary robot shows its site scan, or the shared training scan when installed.
3. Under **Robot access**, choose **Send robot access code** and enter the code. Select **Open planning panel** for the verified robot. On a simulated robot, click the floor to set a destination. Return to the hub’s **Activity** tab for the mission timeline.
4. Choose **Release robot access** to lock that robot. Other verified simulators remain available in this session. Physical transport grants last up to 15 minutes. Individual codes last up to three minutes.
5. For a hardware station, the verified primary planning panel provides the link to its existing drive console. Follow the project’s hardware setup and the fleet stop limitations above before arranging a physical test. The station controller remains independently available.

## 3. Turn on the partner services

Set these values in `.env` and restart the gateway. Use newly issued server keys for any credentials previously shared in chat. The page never needs the values.

| Service | Configuration and demonstration |
| --- | --- |
| Tavily | Set `TAVILY_API_KEY` and open **Venue research**. Visitor information, calendar entries and public notices are searched from the resolved location, with links and excerpts. The registered public venues also use designated publishers and official calendars. [Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) |
| Gemini | Set `GEMINI_API_KEY`. The gateway tries `gemini-4-neon` first. If Google returns model-not-found (404) or unavailable (503), or Neon returns a completed draft with invalid evidence citations, it tries `gemini-4-hydrogen` once and keeps the working fallback until restart. Drafts and reviews record the model that answered. Credential, quota and blocked-content errors surface to the operator. |
| Gradium | Set `GRADIUM_API_KEY` and optionally `GRADIUM_VOICE_ID`. The patient voice link can transcribe a staged interview. In automatic interview mode, Gradium speaks the questions that Gemini prepares. [Gradium documentation](https://docs.gradium.ai/) |
| ClickHouse | For an existing Cloud service, use [Connect MedBot ClickHouse.command](../Connect%20MedBot%20ClickHouse.command). It provisions the telemetry table and saves the dedicated application login after a write/readback check. Mission recording also works offline and replays pending events. See [Cloud and local setup, schema and queries](FLEET_EVENTS.md). |

To enable short drill recordings on the Cerber console, choose a private persistent directory for `MEDBOT_CLIPS_DIR`. With participant consent, the operator can save a ten-second video-only clip of the displayed feed. The file stays on the gateway under robot-scoped authorization. ClickHouse receives its identifier and measured metadata. A disabled camera, missing hardware or absent API key stays visible as unavailable.


To repeat the Gemini image drill, select Cerber 01 and open **Handoff brief**. Attach the [staged Gate A exercise image](../tests/fixtures/cerber-gate-a-drill.jpg) and add the operator observation “Marked Gate A is the rehearsal meeting point.” Confirm sharing and generate the draft. Check which statements cite the image and which cite the operator. Whether the door is unlocked requires a separate observation.


### Connect real position measurements

With the existing core tracking options, MedBot also monitors the upstream phone and robot providers. Use the original `--map`, `--phone-pose` and `--robot-odom` setup described in the [operator README](../README.md). Fresh and aligned robot odometry and phone ARKit observations retain separate source labels. Real tracking, dead reckoning and demo scans can use different coordinate frames. The same gateway correlates the native panel’s incident and planning events with Cerber’s current trial by mission ID. Do not interpret a simulated twin event as evidence that the physical robot moved.

An optional loopback-only HTTP input also accepts measurements from a station estimator. Set `MEDBOT_STATION_POSE_TOKEN` on the gateway and station reporter to the same randomly generated secret of at least 32 characters. Give the reporter the active Cerber 01 mission ID from the Activity tab. It can POST JSON to `/api/station/cerber/pose` with an `Authorization: Bearer …` header. Each sample contains `mission_id`, `frame` set to `gateway`, `measured_at` as a UTC RFC 3339 timestamp, and measured numeric `x`, `y`, and `z` in metres (z up). Send measurements in increasing timestamp order and within five seconds. The gateway returns HTTP 202 for accepted samples. The station credential can submit measurements only.

The fleet overview shows fresh physical measurements separately from the training scan. ClickHouse stores sample receipt time and age. Set `MEDBOT_RECORD_POSITION=1` to also persist the measured coordinates. With no active positioning source, Cerber 01 has no measured trace.

A station with a GNSS receiver can use the same loopback credential to submit WGS84 fixes to `POST /api/station/cerber/gps`. Send the current `mission_id`, UTC `measured_at`, numeric `latitude`, `longitude` and `accuracy_m`. A fix is fresh for two minutes. When a fix expires, the venue tab returns to the deployment pin if one was configured. A physical primary station with no deployment pin shows an unknown location until it receives a fresh fix or the operator supplies a location for a lookup. The iPhone tracking feed provides local map coordinates in metres. Venue research needs geographic latitude and longitude.

A station computer physically beside Cerber 01 can provide a fresh fix using its browser and the same authenticated receiver. With the station gateway running, export its existing `MEDBOT_STATION_POSE_TOKEN` in the local shell and run the following from the checkout. Replace the port with the gateway's port and the mission ID with the value shown in **Activity**.

```sh
.venv/bin/python scripts/share_station_gps.py --gateway-port 8000 YOUR_MISSION_ID
```

Open the station terminal’s one-use link and select **Share this station’s current location once**. The helper passes the sample to the gateway on loopback. The browser never receives the station credential. In the medic hub, select **Station fix or deployment pin**, confirm sharing, and choose **Research this location**. The result labels this source **Station GPS fix**. Renew it with another explicit capture when it expires. Use **Use this device at the scene** for a single medic-device lookup instead. The standard hardware-free preview keeps the station input disabled.

## 4. Verify the build and submission

```sh
uv run --locked pytest
node --test tests/*.test.cjs tests/*.test.mjs
```

Tests use simulated transports and a local event spool. For the sponsor demo, also run a real SMS login and a second SMS for a different robot, open a returned Tavily source, listen to a Gradium turn, check a Gemini evidence ID against the timeline, and confirm the same mission ID in ClickHouse. A site’s mission starts when the gateway starts and ends at orderly shutdown.

The [Aikido push workflow](../.github/workflows/aikido.yml) scans each branch push after installation. A feature push scans the range ending at its new head. A push to the default branch runs a release scan for that revision. Generate the Aikido CI integration token and save it as the GitHub Actions repository secret `AIKIDO_CLIENT_API_KEY`. Missing configuration or an incomplete scan makes the job fail. [Aikido CI API](https://help.aikido.dev/pr-and-release-gating/cli-for-pr-and-release-gating/aikido-ci-api)

For pull requests, a GitHub organization owner can connect `iwosmu/medbot` in Aikido, install **Aikido PR Checks** for this repository, enable dependency, secrets, SAST and IaC scans, and require the resulting check in GitHub’s protected-branch settings. Open a pull request for each code branch so new commits get checked. Review the baseline and each PR result, fix genuine findings, rerun, and attach the final dashboard screenshot showing categories and remaining counts to the hackathon submission. This setup requires access to the team’s Aikido workspace. [GitHub PR gating](https://help.aikido.dev/pr-and-release-gating/github-ci-pr-gating-via-aikido-dashboard)
