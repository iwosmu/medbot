# Fleet telemetry

MedBot's Python gateway writes observations to a local SQLite database. A background task sends pending rows to ClickHouse using its HTTP interface. Robot control does not wait for an insert or a network connection. This stream contains no executable actions.

SQLite also keeps the latest successful Tavily lookup for each robot and mission, whether requested from Venue research or while generating a new handoff. Both views use the station fix or assigned deployment pin, or the public coordinates the medic entered for the selected robot. Finishing a drill copies up to five public source links and bounded excerpts into the saved review. **Historical venue sources from the mission** shows the Berlin date searched, retrieval time, organizer calendar scope, and any supplied page publication dates. An organizer listing describes a planned event. Observations at the scene come from the exercise record.

Set `MEDBOT_EVENTS_DB` to a persistent writable path. It defaults to `$XDG_STATE_HOME/medbot/fleet.sqlite3`, or `~/.local/state/medbot/fleet.sqlite3`. Local records stay available for mission review after upload. Choose the storage retention and access policy for your deployment; this implementation does not automatically expire the local history. To enable export:

| Variable | Value |
| --- | --- |
| CLICKHOUSE_URL | ClickHouse HTTP endpoint, e.g. a Cloud HTTPS endpoint on port 8443. Use HTTPS for a remote service. |
| CLICKHOUSE_DATABASE | Existing target database, default `default`. |
| CLICKHOUSE_USER, CLICKHOUSE_PASSWORD | Credentials for this service, supplied at runtime. |
| CLICKHOUSE_CREATE_TABLE | Defaults to 1. Creates `medbot_fleet_events` once per process. Use 0 for an insert-only credential after an admin has run `SCHEMA` in `src/medbot/fleet_events.py`. |
| MEDBOT_RECORD_POSITION | Set to 1 for local map coordinates in meters from explicit observations and named native pose estimates. Defaults to recording the observation event with coordinates omitted. |

Pass pseudonymous mission, robot and correlation IDs. Each row has a stable event UUID, gateway process UUID and sequence, capture time in UTC and ClickHouse ingestion time. Optional numerical fields are specific to the event:

- `drive_commanded.vx/vy/yaw` are signed normalized joystick inputs. They do not measure speed, distance, posture or completed travel.
- `position_observed.x/y/z` are coordinates from a separately verified source. Specify its frame consistently within a mission. `simulated_position` is a distinct event type, permits synthetic coordinates and must stay labeled in displays.
- The fleet map simulator records `simulated_goal` with the accepted destination in the selected scan's meter coordinates. While walking, it records `simulated_position` up to twice per second with simulated forward speed `vx` in m/s, lateral speed `vy` in m/s and turn rate `yaw` in rad/s. Arrival or stop records the final stationary position and `simulated_arrived` or `simulated_stopped`. Each of these rows carries the source `map_simulator`.
- Camera fields `width`, `height`, `frame_count` and `duration_ms` describe what the provider measured. Leave missing measurements null. A camera view request and receipt of a frame are separate observations. Store video externally, with its own access controls. An opaque `correlation_id` can refer to that recording. Keep URLs, audio, transcript text, exact GPS positions, OTPs, phone numbers and credentials outside this schema.
- A fresh handoff uses one `correlation_id` for `handoff_requested`, `reference_requested`, `reference_returned`, `handoff_generation_started`, `handoff_ready` and subsequent `handoff_reviewed` approval. An operator who hears the receiving medic read back that revision can record `handoff_acknowledged` with the same request ID. A successful `reference_returned.duration_ms` measures the web lookup. A successful `handoff_ready.duration_ms` measures the Gemini generation step. Compare the capture times for a single request to measure the full elapsed time through approval. Historic rows keep their original timestamps and any missing measurements.
- `relay_heard` is a gateway observation of the robot watchdog. Physical motion and the presence of a human require their own evidence.

`record(...)` accepts a row into a bounded in-memory queue from the FastAPI event loop. The worker commits SQLite transactions independently. An abrupt process exit before that commit can lose a queued sample. Rejected input or a full queue increments `dropped`. Normal shutdown tries to drain memory to disk. On upload failure the persisted rows stay pending; when a response is lost, a retry uses the original event IDs and capture times. `ReplacingMergeTree` merges those duplicate rows in the background. Use `FINAL` or group by event ID when exact counts matter. Reconnect replay preserves capture order within the gateway sequence. An old heartbeat’s ingestion time is not evidence of present connectivity.

Get a mission timeline from ClickHouse using a bound parameter:

```sql
SELECT captured_at, robot_id, kind, source, correlation_id, duration_ms
FROM medbot_fleet_events FINAL
WHERE mission_id = {mission:String}
ORDER BY captured_at, source_session, source_seq
```

To inspect requested inputs and independently recorded observations for the same robot:

```sql
SELECT captured_at, kind, vx, vy, yaw, x, y, z
FROM medbot_fleet_events FINAL
WHERE mission_id = {mission:String} AND robot_id = {robot:String}
  AND kind IN ('drive_commanded', 'position_observed', 'simulated_position')
ORDER BY captured_at, source_session, source_seq
```

## Configure and verify ClickHouse

### Set up from a Cloud admin key

On a Mac, download the key export to `~/Downloads/clickhouse-api-key-admin.txt` and open **Connect MedBot ClickHouse.command** in the checkout. From any supported project terminal you can also run:

```sh
python3 scripts/check_fleet_clickhouse.py --admin-key "$HOME/Downloads/clickhouse-api-key-admin.txt"
```

The helper lists Cloud organizations and existing services using HTTPS. It selects a service named `medbot` or the only service available. If there are multiple choices, specify `--service <id>` and, if needed, `--organization <id>`. An organization without a service must first create one in ClickHouse Cloud, where the team can choose its credit or billing settings.

On the selected service, setup creates `medbot.medbot_fleet_events` and a dedicated SQL user. The gateway receives only `SELECT` and `INSERT` on that table. Setup uses ClickHouse's official CLI to run SQL with the admin key. The CLI can bind that key to the selected service's Query API if needed. Existing endpoint roles and IP restrictions apply. The helper uses an installed `clickhousectl` or temporarily downloads version 0.6.0 and verifies its release checksum. Its resumable SQL login is kept in an owner-only, Git-ignored file. The application receives that login in its private `.env` only after the exporter inserts and reads back a setup event over the service's direct HTTPS endpoint. The direct endpoint must allow the gateway's IP. [ClickHouse Query API and permissions](https://github.com/ClickHouse/clickhousectl/blob/v0.6.0/docs/reference/query-api.md)

With clickhousectl v0.6, a new Query API endpoint gets the `sql_console_admin` role. An existing endpoint keeps its roles. If it is read-only or refuses a setup statement, use an existing SQL administrator to run the same setup directly on the service:

```sh
python3 scripts/check_fleet_clickhouse.py --admin-key "$HOME/Downloads/clickhouse-api-key-admin.txt" --sql-admin default
```

Use the name of your service SQL administrator in place of `default` if appropriate. Enter the existing SQL password at the hidden prompt. This path requires privileges to create the database, table and user and to grant `SELECT` and `INSERT` on the telemetry table. Only the dedicated gateway login is saved. Both setup paths reuse the same generated login on retry. [ClickHouse database users and permissions](https://clickhouse.com/docs/products/cloud/guides/security/cloud-access-management/manage-database-users) · [Official example of granting an app table access](https://github.com/ClickHouse/examples/tree/main/applications/report-history)

The [official ClickHouse MCP](https://github.com/ClickHouse/mcp-clickhouse) supports interactive schema inspection and read-only queries. For a read-only agent, use ClickHouse Cloud's OAuth MCP or a separately scoped SQL reader. MedBot sends small telemetry batches through HTTP with acknowledged async inserts so replay can resume after loss of connectivity. [Agent connectivity rule](https://github.com/ClickHouse/agent-skills/blob/main/skills/clickhouse-best-practices/rules/agent-connect-mcp.md) · [Small insert batches rule](https://github.com/ClickHouse/agent-skills/blob/main/skills/clickhouse-best-practices/rules/insert-async-small-batches.md)

### Use existing SQL credentials or local Docker

For ClickHouse Cloud, open your service, choose **Connect → HTTPS**, and copy its HTTPS endpoint. Run this command from the MedBot checkout. Enter the endpoint, database, username and hidden password. [ClickHouse connection guide](https://clickhouse.com/docs/integrations/language-clients/python/index#basic-usage)

```sh
python3 scripts/check_fleet_clickhouse.py --cloud
```

For a local database, start your Docker engine and run the following command. It starts the project’s ClickHouse container on `127.0.0.1:8123`. The named volume holds its data, and the helper saves its generated password in private local configuration.

```sh
python3 scripts/check_fleet_clickhouse.py --local
```

Both options run the actual MedBot exporter against a disposable SQLite file. The verifier creates the telemetry table if configured to do so, inserts one synthetic event with robot ID `setup-check`, and reads the same event UUID back from ClickHouse. A successful verification saves the connection for the preview, which loads it on the next launch with `--services`. Use the command without flags to repeat the check against the configured service. Each check leaves one labelled test event in ClickHouse. The test does not read any existing mission history.

To send the simulator's saved outbox without starting the station, run `python3 scripts/check_fleet_clickhouse.py --sync`. It uses the existing runtime SQL credentials and the preview's saved SQLite file. One invocation sends at most 16 batches of 256 original telemetry rows, with 95 seconds for upload and up to 80 seconds for a read-back of an original event ID. New activity stays queued for the next pass. On macOS and Linux the running recorder and this command share a per-batch lock while the gateway continues recording locally. An interrupted or unacknowledged delivery keeps its original event IDs when retried. The command prints the remaining queue count, including events added during the run. It neither creates a service nor changes its schema or credentials.

The partner verifier performs a separate read-only query on the configured table. It counts setup and mission events ingested in the previous 24 hours. An idle Cloud service can take longer to wake, so this check retries a transient timeout or a temporary HTTP response once, with an 80-second total limit. Trial history and mission metrics still fall back to the local spool within their short dashboard deadlines. A timed-out dashboard read can start one background Cloud wakeup query before the next refresh. The exporter retains unacknowledged batches with their original event IDs.

## Optional drill clips

Set `MEDBOT_CLIPS_DIR` to a dedicated private directory outside the repository and any served static files, on storage with an appropriate access policy. The gateway creates the directory with mode 0700 or checks that an existing path is private. Recording requires the medic's active grant for the chosen robot and explicit consent for each simulated drill recording. The HTTP endpoint does not start a camera or establish that physical participants consented; the operator obtains permission before recording.

The browser POSTs the WebM body as `video/webm` to `/api/fleet/{robot_id}/clips?consent=true`. Optional query parameters are `width`, `height`, `frame_count`, and `duration_ms`; these are client-reported measurements. The gateway limits uploads to 12 MiB, 60 seconds of upload time, one simultaneous upload, and 128 MiB or 100 clips across the gateway. Limits assume the single-worker fleet process. The authenticated list endpoint returns recent clips for the selected robot. The download endpoint rechecks the grant and supports browser byte-range reads. Each file expires after 24 hours and is removed during a sweep within a minute while the application is running, or on the next application start after downtime. A fresh robot grant lets an authorized operator review that robot's retained drill recordings. ClickHouse receives the opaque clip ID and available camera metrics in a `camera_clip_saved` event.

On the primary operator console, check participant consent and press **Record 10 seconds**. The component records only the video track already displayed from the robot. Stop and save early, discard, or let the timer finish. Changing robot grants, losing live video, hiding the page, or leaving the console discards an active clip. A saved clip plays on the same page through its protected URL.

MediaMTX availability changes come from its local status API during authorized console polling: `camera_ready` means the stream path is ready, `camera_idle` means the relay is responding with no ready stream, and `camera_unavailable` means status is unavailable. The browser sends periodic `camera_stream_sample` events from WebRTC inbound video statistics. Divide the change in decoded frame count by the measured interval to calculate received frames per second. The width and height are the reported decoded frame dimensions when the browser provides them. These samples use no recorded image bytes and work independently of opt-in video storage.

## Mission history

`await recorder.trials(robot_id, limit=10)` reviews up to 50 recent missions for the authorized robot. Each row contains the mission and robot IDs, UTC start and last-event times, status, event count, joystick request count, explicit stops, saved clips, rejected drive requests, drive timeouts, driver disconnections, and stale relay observations. The recorder queries a local SQLite aggregate and, when configured, a parameterized ClickHouse aggregate using `FINAL` and a 1.2 second remote deadline. Use a gateway database credential with SELECT permission to see archived trials; an insert-only credential supports local review. Local rows include offline observations and take precedence for the same mission. Every result labels its actual source. A Cloud-only mission with no recorded end is shown as unknown. A prior gateway process with a recorded start and no end is shown as interrupted. Missing starts are null. A recorded disconnection or timeout describes the control link. A rejected command is separate from a sample lost from the in-memory telemetry queue. Queue drops are reported at the process level.

For simulated sites, **Activity → Recent trials** also shows map goals accepted by the planner (`map_goals`), destinations reached (`map_arrivals`), simulator stop events (`map_stops`), and goals rejected by the planner (`map_rejections`). Map stops include manual stops, blocked walks and stops after robot access ends. An arrival increments the arrival count. Missions recorded before these events were introduced show zero in each map column. Joystick commands, drive stops and rejected drive commands retain their own counts.

```sql
SELECT mission_id, countIf(kind = 'simulated_goal') AS map_goals,
       countIf(kind = 'simulated_arrived') AS map_arrivals,
       countIf(kind = 'simulated_stopped') AS map_stops,
       countIf(kind = 'simulated_goal_rejected') AS map_rejections,
       countIf(kind = 'drive_commanded') AS joystick_requests,
       countIf(kind = 'stop_commanded') AS stops,
       countIf(kind = 'camera_clip_saved') AS clips,
       countIf(kind = 'drive_rejected') AS rejections,
       max(captured_at) AS last_event_at
FROM medbot_fleet_events FINAL
WHERE robot_id = {robot:String}
GROUP BY mission_id
ORDER BY last_event_at DESC, mission_id
LIMIT {limit:UInt32}
```


## Native station observations

The primary station reads the robot odometry and phone pose receivers already served by `/api/pose`. Configure them with the station's `--robot-odom` and `--phone-pose` options and place them on the floor map using the station console. The robot's leg odometry estimates its position while standing. ARKit estimates the **phone's** position. Their floor-map coordinates have an independent origin from the fleet's illustrated scene and external station tracking frame.

Every 250 ms the gateway checks the native receivers. A change of receiver state emits `tracking_waiting`, `tracking_unplaced`, `tracking_lying`, `tracking_limited`, `tracking_stale`, or `tracking_available`. A fresh, placed sample emits `position_estimated`, at most once per second per source during continuous tracking. `source` distinguishes `robot_odometry` and `phone_arkit`. `duration_ms` is the age since the sensor update arrived at the gateway. Robot height, phone session and device identity stay local. The robot-scoped overview exposes fresh estimates in `native_tracking`; the timeline stores coordinates only with `MEDBOT_RECORD_POSITION=1`. A stale source retains its state and age and supplies no current coordinates. File and command input may carry replayed observations; freshness refers to arrival at the gateway.

The station forwards successful new incident creates, edits and deletions from its append-only incident store as `incident_created`, `incident_updated` and `incident_deleted`. The source is `incident_store` and the correlation ID is the generated tag ID. The case name, type, notes, outcome and coordinates stay in the station log. Events from older runs and digital twin motion are excluded from this feed. The native nav follower currently runs in the standalone bench. Where a follower uses a fleet-managed driver, `navigation_engaged`, `navigation_commanded`, `navigation_write_failed`, `navigation_released` and `navigation_cancelled` capture the driver token lifecycle. The normalized sticks report a successful local transport write. The offline `nav.track` tool processes recordings separately.

### Evidence in the mission review

**Activity** displays the gateway's full UTC capture time, including milliseconds. **Recent trials** shows the drill finish timestamp and elapsed time between the recorded mission start and drill finish for both local and Cloud trials. A later debrief or gateway shutdown has its own timestamp. Missing starts or finishes leave the corresponding duration blank. Individual events in the live timeline and saved mission reviews show time since that robot's mission start when recorded.

In **Activity → After-action review**, **Mission timeline (UTC)** (`T2`) shows when the gateway recorded events such as incident creation, a saved mission note and handoff approval. For each event type, the timeline lists the first two and last two occurrences and gives the total number omitted. SQLite retains the full sequence.

**Mission database evidence** shows the committed SQLite count from `T1`, the ClickHouse count from `C1` and the number of distinct event kinds for each. Those totals come directly from the recorded counts at the review cutoff. Handoff prose describes what was known when a draft was generated. Later approval and read-back records are available separately in the frozen review. **Recent trials** can show the local history while the gateway retries a ClickHouse query.

`T1.operational_metrics` summarizes committed events for the selected robot and mission. `C1.operational_metrics` is computed independently from a parameterized ClickHouse query using `FINAL`. A partial archive can give different results while the gateway replays pending events. The ClickHouse response identifies whether its query succeeded. Each metric counts only observations present in its named source.

- `start_to_first_robot_verification_ms` and `start_to_first_medic_approved_handoff_ms` measure elapsed gateway time from the recorded start. Approval requires a persisted `handoff_reviewed` event. Either elapsed time is null if a required event is absent or out of order.
- `control` distinguishes joystick commands, navigation writes, rejections, drive timeouts and failed navigation writes. `simulated_map` counts accepted goals, rejected goals, arrivals and stops. Command counts alone cannot establish that a physical robot moved.
- `position_traces` has separate entries for measured station samples, native tracking estimates and simulator samples. Each gives the sample count, the number with stored XY and the time between the first and last sample when at least two exist. `coordinate_span_xy_m` gives the numerical range along each map axis for at least two XY samples from one source and gateway session. It is null for multiple sources, insufficient samples or withheld coordinates. This span describes the recorded footprint. It cannot establish actual distance walked or continuous coverage.
- `mission_notes_saved` counts committed notes. Saving a generated note and its `mission_note_saved` event uses one SQLite transaction. Retrying the same note creates one logical event. ClickHouse receives the event type, fixed `gemini_note` source, scoped IDs, sequence and timestamp. The note text, camera bytes and speech stay out of the event.

## Reconstructing a handoff

SQLite stores each approved revision alongside its cited evidence. Opening a revision in the verified robot workspace shows the source records as they were supplied for that draft. For a cited frame, the record stores its SHA-256 fingerprint. Public references include their titles and links. The signed-in fleet overview continues to show the latest approved text. Older installations can recover the last approval that the former storage format retained. Earlier overwritten drafts and their inputs cannot be reconstructed.

Approval and operator-reported read-back each write the private revision state and its exportable event in a single SQLite transaction. A duplicate submission leaves a single event. ClickHouse receives the milestone, correlation ID and UTC capture time. The operator’s account, approved prose and selected images stay outside the ClickHouse telemetry table. A read-back records what an operator reported hearing and does not establish the receiver’s identity, crew dispatch, arrival or patient outcome.

In the live handoff, `A11` records the mission and robot, transport evidence, capture coverage, first recorded milestones and request intervals. The frozen review includes these in `T3`. Each measured interval needs one ordered start and end with the same correlation ID. The review shows how many starts, ends and matched pairs exist across the entire ledger and the UTC endpoints of the latest pair. Local and cloud count parity covers committed events. The gateway-wide dropped counter cannot identify which mission lost a sample.

`A7` and the review’s `T4` sample operator-submitted accounts with note IDs, submission times, source attribution where supplied, and an omitted-note count. A changed account can be reviewed alongside earlier wording. A note timestamp dates its submission. The model must cite the evidence for an action, distinguish a speaker’s account from a map or camera observation, and flag uncertainty when separate observations cannot be linked to one person. The human reviewer assesses whether a proposed improvement follows from the recorded facts.
