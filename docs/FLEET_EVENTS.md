# Fleet telemetry

MedBot's Python gateway writes observations to a local SQLite database. A background task sends pending rows to ClickHouse using its HTTP interface. Robot control does not wait for an insert or a network connection. This stream contains no executable actions.

SQLite also keeps the latest successful Tavily lookup for each robot and mission. Finishing a drill copies up to five public source links and bounded excerpts into the saved review. **Venue sources at drill finish** shows the Berlin date searched, retrieval time, organizer calendar scope, and any supplied page publication dates. An organizer listing describes a planned event. Observations at the scene come from the exercise record.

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
- `relay_heard` is a gateway observation of the robot watchdog. Physical motion and the presence of a human require their own evidence.

`record(...)` accepts a row into a bounded in-memory queue from the FastAPI event loop. The worker commits SQLite transactions independently. An abrupt process exit before that commit can lose a queued sample. Rejected input or a full queue increments `dropped`. Normal shutdown tries to drain memory to disk. On upload failure the persisted rows stay pending; when a response is lost, a retry uses the original event IDs and capture times. `ReplacingMergeTree` merges those duplicate rows in the background. Use `FINAL` or group by event ID when exact counts matter. Reconnect replay preserves capture order within the gateway sequence. An old heartbeat’s ingestion time is not evidence of present connectivity.

Get a mission timeline from ClickHouse using a bound parameter:

```sql
SELECT captured_at, robot_id, kind, source, duration_ms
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

For ClickHouse Cloud, open your service, choose **Connect → HTTPS**, and copy its HTTPS endpoint. Run this command from the MedBot checkout. Enter the endpoint, database, username and hidden password. [ClickHouse connection guide](https://clickhouse.com/docs/integrations/language-clients/python/index#basic-usage)

```sh
python3 scripts/check_fleet_clickhouse.py --cloud
```

For a local database, start your Docker engine and run the following command. It starts the project’s ClickHouse container on `127.0.0.1:8123`. The named volume holds its data, and the helper saves its generated password in private local configuration.

```sh
python3 scripts/check_fleet_clickhouse.py --local
```

Both options run the actual MedBot exporter against a disposable SQLite file. The verifier creates the telemetry table if configured to do so, inserts one synthetic event with robot ID `setup-check`, and reads the same event UUID back from ClickHouse. A successful verification saves the connection for the preview, which loads it on the next launch with `--services`. Use the command without flags to repeat the check against the configured service. Each check leaves one labelled test event in ClickHouse. The test does not read any existing mission history.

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
