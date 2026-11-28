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

The Mac preview runs three simulated robots. Each starts at its assigned place in the processed LiDAR map and has its own mission, movement history and robot-access check. The three Berlin pins identify public venues for research. The fleet workspace supports click-to-walk.

## Try the app on a Mac

For a rehearsal with configured cloud services and saved mission history, double-click [Open MedBot Rescue Drill.command](../Open%20MedBot%20Rescue%20Drill.command) in Finder. You can also run the launcher from Terminal.

```sh
"./Open MedBot Preview.command" --services
```

The launcher opens the fleet in your browser and prints the local URL in Terminal. It tries **http://127.0.0.1:8766/** first and picks a free port if needed. Sign in as `medic` with the temporary password printed in Terminal. Enter the first six-digit Terminal code to browse. Choose a robot and select **Send robot access code**. Enter the second Terminal code, then click a reachable spot on the floor. Select **Stop simulated walk** or switch locations to stop. Each robot needs its own verification once per medic session. You can return to any unlocked simulated robot after switching tabs, changing sites or refreshing the page. **Release robot access** locks that robot. Signing out or reaching the one-hour session limit locks all robots.

With `--services`, local events persist in `~/.local/state/medbot/preview.sqlite3` (under `$XDG_STATE_HOME` if set). The launcher loads configured partners from your environment or private `.env`. Double-clicking [Open MedBot Preview.command](../Open%20MedBot%20Preview.command) or running it without flags starts an offline rehearsal with a temporary database. Keep Terminal open while using the demo. Press Control-C there to stop it.

### Run a patient encounter

1. Verify **Cerber 02** and open **Patient drill**. Alex, Robin and Sam are fictional adults placed on reachable parts of the scanned floor. Choose a name or click a figure. Cerber can speak with someone within 2.2 metres and with a clear line of sight.
2. Enable Gradium audio to hear both sides through the computer. Enable Gemini sharing to send the simulated camera and the exercise dialogue. Select **Approach and interview**. Cerber walks to a separate spot near the person, then asks how they feel, whether they want someone to come, and what to tell the medic. With sharing enabled, Gemini can phrase the questions. If the provider is unavailable or the response falls outside the exercise topics, Cerber uses the scripted prompts. Each fictional person gives consistent answers within the run. Text works with audio off.
3. The robot-height camera records a short silent clip and three timed images during check-in. Gemini receives the selected still, the available recording, the images and the conversation. Browsers without WebM recording send the timed images. Read the report, expand **Review recorded camera evidence**, then choose **Request an exercise crew** or **Continue observation** to record the medic’s decision in the simulation.
4. Select **Finish drill and generate review**. The gateway freezes the recorded scenario. Gemini uses committed mission events, encounter evidence and medic decisions for its after-action review. If ClickHouse is configured, the gateway also queries that robot and mission there. Open **Mission database evidence** to inspect the recorded counts. Restart the preview with `--services` for a fresh exercise and open **Previous exercises** to read completed reviews.

Select **Speak a command** or press **Option–V** on a Mac. Give the microphone permission or type into the voice panel. Try “show activity,” “move the robot to the right,” “talk to the nearest patient,” or “open the after-action review.” Review the proposed action before confirming movement or an interview. The simulator uses Gradium for speech and Gemini to interpret requests beyond the built-in phrases.

### Configure Tavily venue research

1. Sign in to the [Tavily dashboard](https://app.tavily.com/home) and copy your API key.
2. From the checkout, run `open -e .env` on a Mac. Add or replace `TAVILY_API_KEY=your-key-here` and save the file. The private configuration is ignored by Git.
3. Restart the preview with `--services`. Open **Venue research** at the selected location. Tavily searches for public plans and visitor access, an organizer’s calendar for today in Berlin, and recent notices. Tavily Extract also reads the registered organizer page. A date match shows the published entry beside its location and citation. The tab reuses results less than 15 minutes old. **Refresh sources** makes a fresh request.
4. Open the source to confirm the event date and named venue. A nearby museum, cathedral or former airport terminal can have its own schedule. The displayed calendar date and page publication date describe different things. An empty date match means that the checked page supplied no matching listing. [Tavily API quickstart](https://docs.tavily.com/documentation/quickstart)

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
| Tavily | Set `TAVILY_API_KEY` and open **Venue research**. The three searches use the registered public GPS pin, venue and city. Each source links to the public page and shows an excerpt. Operator domains are configured for each demo venue. [Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) |
| Gemini | Set `GEMINI_API_KEY` for a project with access to `gemini-4-neon`. Choose **Handoff brief**, optionally add a staged JPEG or exercise observation, confirm sharing and generate the draft. Gemini receives recent mission events, available venue research and the evidence you select. It can describe a mannequin’s visible posture, nearby landmarks and signs. The draft identifies sources and unanswered questions for the medic. The originating session can approve the draft within five minutes. Other signed-in browsers can see the last approved handoff. [Check model availability](../assess/README.md#the-model) |
| Gradium | Set `GRADIUM_API_KEY` and optionally `GRADIUM_VOICE_ID`. Verify the selected robot, open **Voice drill**, select a role and obtain participant consent. The browser captures a short microphone turn. The server streams PCM to Gradium for transcription and synthesizes a read-back for the browser speaker. Use a device at the scene to let the actor hear the reply. The current hardware has no integrated microphone/speaker bridge. [Gradium documentation](https://docs.gradium.ai/) |
| ClickHouse | For Cloud, set `CLICKHOUSE_URL` to the HTTPS HTTP interface, plus database, user and password. For a local instance set a strong `CLICKHOUSE_PASSWORD`, start `docker compose --env-file .env -f compose.clickhouse.yml up -d` and set `CLICKHOUSE_URL=http://127.0.0.1:8123`. Local event recording starts even when ClickHouse is unavailable. The background worker replays committed rows after reconnection. See [schema, queries and clip storage](FLEET_EVENTS.md). |

To enable short drill recordings on the Cerber console, choose a private persistent directory for `MEDBOT_CLIPS_DIR`. With participant consent, the operator can save a ten-second video-only clip of the displayed feed. The file stays on the gateway under robot-scoped authorization. ClickHouse receives its identifier and measured metadata. A disabled camera, missing hardware or absent API key stays visible as unavailable.

Each generated handoff and review shows the model ID alongside its evidence references. New runs request `gemini-4-neon`. Saved reports retain the model ID recorded when they were generated.

To repeat the Gemini image drill, select Cerber 01 and open **Handoff brief**. Attach the [staged Gate A exercise image](../tests/fixtures/cerber-gate-a-drill.jpg) and add the operator observation “Marked Gate A is the rehearsal meeting point.” Confirm sharing and generate the draft. Check which statements cite the image and which cite the operator. Whether the door is unlocked requires a separate observation.

On the Voice drill tab, the medic can say “show activity” and approve navigation. A volunteer can propose a 25 cm step on a verified map simulator and confirm it. A patient actor can practice hearing and answering the scripted prompt.

### Connect real position measurements

With the existing core tracking options, MedBot also monitors the upstream phone and robot providers. Use the original `--map`, `--phone-pose` and `--robot-odom` setup described in the [operator README](../README.md). Fresh and aligned robot odometry and phone ARKit observations retain separate source labels. Real tracking, dead reckoning and demo scans can use different coordinate frames. The same gateway correlates the native panel’s incident and planning events with Cerber’s current trial by mission ID. Do not interpret a simulated twin event as evidence that the physical robot moved.

An optional loopback-only HTTP input also accepts measurements from a station estimator. Set `MEDBOT_STATION_POSE_TOKEN` on the gateway and station reporter to the same randomly generated secret of at least 32 characters. Give the reporter the active Cerber 01 mission ID from the Activity tab. It can POST JSON to `/api/station/cerber/pose` with an `Authorization: Bearer …` header. Each sample contains `mission_id`, `frame` set to `gateway`, `measured_at` as a UTC RFC 3339 timestamp, and measured numeric `x`, `y`, and `z` in metres (z up). Send measurements in increasing timestamp order and within five seconds. The gateway returns HTTP 202 for accepted samples. The station credential can submit measurements only.

The fleet overview shows fresh physical measurements separately from the training scan. ClickHouse stores sample receipt time and age. Set `MEDBOT_RECORD_POSITION=1` to also persist the measured coordinates. With no active positioning source, Cerber 01 has no measured trace.

## 4. Verify the build and submission

```sh
uv run --locked pytest
node --test tests/*.test.cjs tests/*.test.mjs
```

Tests use simulated transports and a local event spool. For the sponsor demo, also run a real SMS login and a second SMS for a different robot, open a returned Tavily source, listen to a Gradium turn, check a Gemini evidence ID against the timeline, and confirm the same mission ID in ClickHouse. A site’s mission starts when the gateway starts and ends at orderly shutdown.

The [Aikido push workflow](../.github/workflows/aikido.yml) scans each branch push after installation. A feature push scans the range ending at its new head. A push to the default branch runs a release scan for that revision. Generate the Aikido CI integration token and save it as the GitHub Actions repository secret `AIKIDO_CLIENT_API_KEY`. Missing configuration or an incomplete scan makes the job fail. [Aikido CI API](https://help.aikido.dev/pr-and-release-gating/cli-for-pr-and-release-gating/aikido-ci-api)

For pull requests, a GitHub organization owner can connect `iwosmu/medbot` in Aikido, install **Aikido PR Checks** for this repository, enable dependency, secrets, SAST and IaC scans, and require the resulting check in GitHub’s protected-branch settings. Open a pull request for each code branch so new commits get checked. Review the baseline and each PR result, fix genuine findings, rerun, and attach the final dashboard screenshot showing categories and remaining counts to the hackathon submission. This setup requires access to the team’s Aikido workspace. [GitHub PR gating](https://help.aikido.dev/pr-and-release-gating/github-ci-pr-gating-via-aikido-dashboard)
