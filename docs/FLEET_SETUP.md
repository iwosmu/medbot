# Run the medic fleet demo

This revision runs one local gateway process, one pre-enrolled medic account and three robot identities. Cerber 01 uses the existing Lite3 camera and drive adapter. Cerber 02 and 03 run in memory and send no hardware commands. Each has its own stop timer, driver ownership, mission ID, telemetry and authorization checks. The three Berlin pins identify demo venues for research. The fleet and planning views share the LiDAR renderer and can load a separate map for each robot.

## Try the app on a Mac

Double-click [Open MedBot Preview.command](../Open%20MedBot%20Preview.command) in Finder. It opens the fleet in your browser and prints the local URL in Terminal. It tries **http://127.0.0.1:8766/** first and picks a free port if needed. Sign in as `medic` with the temporary password printed in Terminal. Terminal displays a fresh six-digit code for each login or robot-control request. Choose Cerber 02 to try driving, then switch to Cerber 03 to see its separate access check.

The local preview runs three simulated robots, keeps mission data in a temporary directory, and uses a terminal inbox for the two verification steps. Cloud services are offline. Keep the Terminal window open while using the demo. Press Control-C there to stop it.

### Try live SMS with simulated robots

On a Mac, double-click [Open MedBot SMS.command](../Open%20MedBot%20SMS.command) in Finder. You can also run the launcher from this checkout in Terminal.

```sh
"./Open MedBot Preview.command" --sms
```

The launcher reads the medic’s enrolled phone and Vonage credentials from your private `.env`. If your secret is saved and the account key is missing, the Mac launcher opens the Vonage dashboard. Sign in, open **Settings → API Settings** and copy the public **API Key** from the account dropdown. Press **Return** in Terminal to let the launcher read it from the clipboard once for this run. You can also type the key at the hidden prompt. [Vonage API settings](https://developer.vonage.com/en/dashboard/control/api-settings)

When MedBot opens in your browser, enter the medic username and password shown in Terminal, or use your enrolled password if you configured one. Successful password entry requests a six-digit SMS code for the enrolled phone. Connecting to a robot requests a separate code. Both challenges use live Vonage Verify and consume account credit. All three robots are simulated.

### Load the real LiDAR scenes

Download the project's iPhone capture to Downloads. Both Mac launchers recognize the original filename, prepare the map on first use, and reuse the local copy on later launches. The measured geometry covers a single building. Cerber 01 opens its overview, Cerber 02 opens the east corridor, and Cerber 03 opens the south corridor. The Berlin coordinates identify the separate venue research exercises. [Project LiDAR release](https://github.com/iwosmu/medbot/releases/tag/scan-2026-11-28)

To prepare the reference scan manually, run `uv run --locked python scripts/prepare_fleet_scan.py` from the checkout. For the optional **Model** view, run `uv run --locked --group localize python scripts/prepare_fleet_scan.py --model` before starting the gateway. **Points** shows the measured color. Drag to orbit, scroll to zoom, and select **Top** or **Fit** to see the whole space. In the fleet preview, focus the map and press **Home** to restore the selected robot’s starting view.

To give a robot its own capture, run the following command with its ID and capture path, then restart the gateway. Use `cerber`, `cerber-02`, or `cerber-03`. A station map supplied with `--map` takes precedence for Cerber 01. All maps are read from the local `maps/` directory or station map path and served to signed-in medics.

```sh
uv run --locked python scripts/prepare_fleet_scan.py /path/to/site.ply --output-dir maps/cerber-02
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
uv run --env-file .env medbot --no-video
```

Open **http://127.0.0.1:8000**. For the first rehearsal choose **Cerber 02** or **Cerber 03**.

1. Enter the enrolled username and password. Enter the six-digit Vonage SMS code. The fleet page now exposes the three sites, their previews, public venue research, logistics handoffs and mission history.
2. Open the 3D planning panel and switch locations in its site selector. Cerber 01 uses the native scan and mission dashboard when a map is loaded. Each additional venue opens its assigned capture or its camera view in the shared training scan. In the fleet workspace, drag its 3D preview to orbit or use the zoom buttons. Browsing needs no additional SMS.
3. Choose **Send robot access code**. Enter the new code and open that robot’s controls. Hold and release a simulated drive control. Look in **Activity** for the applied joystick input and simulated trace.
4. Disconnect and select the other simulated robot. Its controls require a fresh challenge. One browser drive socket owns a robot at a time. Logout, grant expiry or disconnect invalidates control. A closed drive connection requires fresh verification. Sessions last up to one hour, robot grants up to 15 minutes, and individual codes up to three minutes.
5. For physical controls, follow the [hardware setup](../README.md#run-with-cerber), start without `--no-video`, verify **Cerber 01** and open its operator console. The separate vendor controller remains available at the station. The web gateway protects its own remote-control and media entry points. Keep the underlying robot UDP/RTSP network restricted to the station.

## 3. Turn on the partner services

Set these values in `.env` and restart the gateway. Use newly issued server keys for any credentials previously shared in chat. The page never needs the values.

| Service | Configuration and demonstration |
| --- | --- |
| Tavily | Set `TAVILY_API_KEY` to a key issued by Tavily. Select a pinned location and choose **Venue research → Search venue**. The gateway searches its public venue name and city for visitor maps and entrances, plus a separate date-specific search for events and public notices. Review the URL, retrieval date and excerpt. A pin selects a venue in this demo. A published map or event listing does not establish what is happening on scene. [Search API](https://docs.tavily.com/documentation/api-reference/endpoint/search) |
| Gemini | Set `GEMINI_API_KEY` for a project with access to `gemini-4-hydrogen`. Choose **Handoff brief**, optionally add a staged sign/equipment JPEG or exercise observation, confirm sharing and generate the draft. Gemini receives recent distinct mission observations and the selected venue’s source excerpts. The server validates the returned evidence IDs. The medic reviews the summary, citations and unresolved questions, then can approve the draft for this mission. Other signed-in browsers see the last approved handoff. The originating session must approve within five minutes. The gateway stores the approved summary and cited public links locally. Use fictional, nonclinical exercise material. [Model](https://aistudio.google.com/docs/models/gemini-4-hydrogen) |
| Gradium | Set `GRADIUM_API_KEY` and optionally `GRADIUM_VOICE_ID`. Verify the selected robot, open **Voice drill**, select a role and obtain participant consent. The browser captures a short microphone turn. The server streams PCM to Gradium for transcription and synthesizes a read-back for the browser speaker. Use a device at the scene to let the actor hear the reply. The current hardware has no integrated microphone/speaker bridge. [Gradium documentation](https://docs.gradium.ai/) |
| ClickHouse | For Cloud, set `CLICKHOUSE_URL` to the HTTPS HTTP interface, plus database, user and password. For a local instance set a strong `CLICKHOUSE_PASSWORD`, start `docker compose --env-file .env -f compose.clickhouse.yml up -d` and set `CLICKHOUSE_URL=http://127.0.0.1:8123`. Local event recording starts even when ClickHouse is unavailable. The background worker replays committed rows after reconnection. See [schema, queries and clip storage](FLEET_EVENTS.md). |

To enable short drill recordings on the Cerber console, choose a private persistent directory for `MEDBOT_CLIPS_DIR`. With participant consent, the operator can save a ten-second video-only clip of the displayed feed. The file stays on the gateway under robot-scoped authorization. ClickHouse receives its identifier and measured metadata. A disabled camera, missing hardware or absent API key stays visible as unavailable.

On the Voice drill tab, the medic can say “show activity” and approve navigation. A volunteer can propose a short movement on a verified simulated robot and confirm it. A patient actor can practice hearing and answering the scripted prompt. The physical robot remains under manual drive control.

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
