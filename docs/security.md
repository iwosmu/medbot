# Security

What can reach medbot and the robot, what was scanned, what was fixed, and
what is still open. Scanned and fixed on 2026-11-28 (issue #12). Raw scanner
output is kept outside git, on the laptop that ran the scans.

## Threat model

Cerber is a robot that walks. The worst outcome is a command that moves
it when nobody meant it to, or a stop that does not arrive. Secrets come
second: the pictures of a casualty, and the API keys.

Who can send the robot commands:

- **Anyone on the robot's wifi.** The robot's wifi and SSH still use the
  vendor's credentials (#3). The vendor's motion controller listens on UDP
  43893 on every interface of the robot (`192.168.2.1`), with no
  authentication. So anyone who joins the wifi can drive the robot directly,
  around medbot and around the watchdog. **This is the largest open risk, and
  no code in this repo can close it.** It needs new wifi and SSH credentials
  and a firewall rule on the robot (onboard/README.md, "Close port 43893").
  On Cerber the IPv4 rule starts at boot since 2026-11-29 (lo and the
  Jetson only; the unit `medbot-cerber-fw.service`, to be replaced by the
  repo's `onboard/medbot-robot-fw.sh`).
- **medbot's page**, through medbot on the laptop.
- **The watchdog** (`onboard/medbot_watchdog.py`; on Cerber the user
  systemd unit `medbot-watchdog.service` since 2026-11-29, with the key). It
  passes on only known commands, clamps speed, and stops the robot 500 ms
  after the last velocity. It refuses to start without `--key-file` (an
  HMAC with a counter on every datagram and on every ack); only
  `--insecure-no-key` starts it without one, for a bench. medbot with
  `--relay` refuses to start without the same key (`MEDBOT_RELAY_KEY_FILE`
  or `--relay-key-file`), unless `--relay-insecure`, and with a key it never
  takes an unsigned ack. `--listen` (one address) and `--allow-from` (a
  source address list) are optional. With the key, a spoofed or copied
  datagram is dropped (onboard/README.md, "Who may send").

What listens on which address:

| Program | Address | Who can reach it | Why |
|---|---|---|---|
| medbot web server and drive WebSocket | `127.0.0.1:8000` (`--port`) | this laptop only | Without `--fleet`: no login; every route that can move the robot checks Host and Origin, so another web page in this browser cannot drive it. With `--fleet` (PR #38): the enrolled medic signs in with a password and a Vonage SMS code, a second code unlocks one robot, and the grant is checked again while driving; the stop routes still need only Host and Origin, a stop never waits for a sign-in. |
| medbot hub: `/api/v1`, `/mcp/` (docs/ARCHITECTURE.md) | `127.0.0.1:8000` (`--port`), on medbot's server | this laptop only | A bearer token on every request (`medbot hub token create`; stored as SHA-256, file mode 0600), and the same Host/Origin check. Tools read the pose, the map and the log, and append notes; none reaches the driver or the robot link. Plugins run in medbot's process: installing one is a reviewed decision. |
| medbot `--phone-pose` | UDP `0.0.0.0:<port>` unless `HOST:PORT` is given | beyond loopback only with `--phone-pose-from ADDR[,ADDR]`, and then only those addresses or networks (recommended for the live phone, which sends over Tailscale, the USB cable and the wifi: `--phone-pose-from 100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`). Without it medbot refuses to start | The phone is another device on the wifi; it must reach the laptop. Before any parsing the listener drops a datagram from a sender not in `--phone-pose-from`, one over 4096 bytes, and anything over 120 datagrams a second from one address or 400 a second in all (the app sends 30 a second on each path); `/api/pose` counts them in `dropped`. A new session from another address does not replace a live one (a pose in the last 0.5 s): it would drop the operator's "The phone is here". The phone's own next session comes from an address it already used, or after 0.5 s of silence. The poses have no authentication: a sender inside `--phone-pose-from` that copies the live session can still move the marker. Since `fb45acf` it sends one small ack a second back to at most 4 senders whose poses decode. A spoofed pose buys at most one ack a second to the spoofed address for 10 minutes: a low-rate reflector, not an amplifier. **A pose never reaches the driver**: it moves the marker on the map, nothing else. The walk by itself (bench only, not wired into the app) does steer on the placed pose: once it is wired, a spoofed pose could steer a walk. |
| MediaMTX (started by medbot) | RTSP `:8554`, WebRTC `127.0.0.1:8889`, API `127.0.0.1:9997`; WebRTC media UDP `:8189` | WebRTC signalling and API on loopback; RTSP and media port on every interface | The API needs the user `medbot` and the password of this run, also on loopback: medbot makes it at start (or takes `MEDBOT_MEDIAMTX_PASS`) and gives it to MediaMTX in `MTX_AUTHINTERNALUSERS_0_PASS`. No path that carries the camera or a person's voice opens without a password, also on loopback (`rtspAuthMethods: [basic]`). medbot's own readers sign in: the WHEP proxy, the voice proxy and the interview as `medbot`; the recorder's ffmpeg as `reader`, a read-only user for `cam`, `phone-mic` and `phone-robot` with its own password per run (`MTX_AUTHINTERNALUSERS_1_PASS`). medbot publishes `phone-robot` and `phone-robot-ahead` as `medbot`. Loopback may publish and read only `fake` (the stand-in camera) with no password. No web page gets a CORS answer (`apiAllowOrigins`, `webrtcAllowOrigins` empty). Private networks (wifi, cable, link-local, tailnet) may only publish `phone-mic` and read `phone-speaker`, `phone-robot` and `phone-robot-ahead` (`mediamtx.yml`, no password: anyone on those networks can send on `phone-mic` or listen to the speaker paths; camera and API stay refused). The media port needs a session's ICE credentials. |
| Watchdog, on the robot | UDP `0.0.0.0:43990` (`--listen`) | only a holder of the key (`--key-file`, required; `--insecure-no-key` only for a bench); with `--allow-from`, also only those addresses. On Cerber: `--allow-from 192.168.5.100`, and a firewall rule (at boot, `medbot-cerber-fw.service`, later `medbot-robot-fw`) lets only `lo` and the Jetson reach 43990 | medbot on the laptop sends to it. |
| Watchdog's phone port, on the robot (`--phone-link`, off by default) | UDP `<inner address>:43991` | the robot's inner network (the Jetson) | The phone bridge sends the phone's state. A sender can make the robot stay (at most `--interview-max-s`, 600 s, per lost link) or end a leg; it cannot start a movement. No authentication: bind it to the inner address and use `--phone-from`. Not forwarded by `medbot-remote-fw.sh`. |
| The phone app's link port (not built yet) | TCP `127.0.0.1:47810` on the phone | the Jetson over the USB cable (usbmuxd), after "Trust" | docs/phone-robot-link.md. On loopback, so the wifi does not reach it. |
| Report relay, on the robot | UDP `127.0.0.1:43897` in; subscribe on `0.0.0.0:43899` | in: loopback senders only by default; a listen address beyond loopback needs `--listen-from`, or it refuses to start. Subscribe: anyone on the wifi; with `--subscribe-from`, those addresses only | The reports are not secret from the wifi. Since this pass, a subscribed laptop keeps them until it stops asking. |
| Walking bench (`medbot.nav`) | UDP `127.0.0.1` for reports and phone poses | this laptop only | Bench only; not started by medbot's page. `ReportListener` binds to loopback by default and takes reports from one sender (`only_from`). A bind to another address without `only_from` or a relay to subscribe to is refused: the vendor's reports have no authentication. Its count of datagram kinds is bounded (32 kinds, the rest in one count). |
| `assess/scripts/phone-bench.sh` | HTTPS `:8899` and WebRTC media UDP `:8199`, user `phone` with a random password, may publish to `phone` only; RTSP `127.0.0.1:8564` (all interfaces only with `PHONE_BENCH_APP=1`) | the wifi, with the password | A phone publishes its camera to it. |

When the operator works from another place (#3, #12), medbot must listen
beyond loopback. Then it needs TLS (the page already uses `wss` when it is
served over `https`) and a Host/Origin list made from the deployed address. The medic login here runs on a single loopback gateway.

## What was scanned, with which tool

| Tool | Version | What | Before | After |
|---|---|---|---|---|
| pip-audit | 2.10.1 | `uv.lock` and `assess/uv.lock`, all groups and extras | 0 | 0 |
| osv-scanner | 2.7.1 | both lockfiles | 0 | 0 |
| Aikido (the owner's account) | n/a | the repo | av: 1 HIGH; file read: 1 MEDIUM (6 files); 1 LOW websocket; 1 LOW assert (2 files) | fixed, see below; the rescan is Aikido's |
| semgrep | 1.187.0 | `p/default` (and once `p/python`, `p/security-audit`, `p/owasp-top-ten`, `p/javascript`, `p/github-actions`) | 1 ERROR (a plain-text WebSocket URL), 1 MEDIUM (no uv cooldown) | 0 |
| bandit | 1.9.4 | `src`, `onboard`, `scripts`, `assess/src`, `assess/scripts` | 0 HIGH, 8 MEDIUM, 13 LOW | 0 HIGH, 0 MEDIUM, 12 LOW (false positives, below) |
| gitleaks | 8.30.1 | the tree, and the history of all refs after a fetch (137 commits with a diff of 145) | 1 (a test placeholder) | 0; the old commit is in `.gitleaksignore` |
| zizmor, actionlint | 1.33.1, 1.7.12 | `.github/workflows/` | (no workflow) | 0 |
| licences (`importlib.metadata`) | n/a | both environments | no GPL or AGPL. MPL-2.0: certifi, tqdm (used unchanged). av is BSD-3-Clause; the FFmpeg libraries its wheels bundle were not checked | same |

Semgrep's default ignore skips the test folders. The tests were not scanned.
`assess/phone/mediamtx.phone.template.yml` holds `@...@` placeholders, so
semgrep cannot parse it as YAML.

## What was fixed

| Finding | Fix | Commit |
|---|---|---|
| PyAV 19.0.2: memory corruption, crash or code execution (Aikido HIGH; no GHSA or OSV entry, so pip-audit and osv-scanner missed it) | `av>=18.1.1`, excluding 19.0.0 to 19.0.2. 18.1.1 has the fixes; no 19.x release has them yet | `76077b9` |
| Files read from a path with no check (Aikido MEDIUM) | One checked read: resolved, a regular file, the expected suffix, a size limit (`src/medbot/files.py`, `assess/src/assess/files.py`) | `6f2579e` |
| `assess reassess` opened the picture names written in `report.json`, so a report from elsewhere could send any picture on the machine to the model (with gemini, to Google) | Pictures must be inside the report's folder; a transcript must be .json, .txt or .md | `681dc36` |
| A plain-text WebSocket URL written into the page (Aikido LOW, semgrep ERROR) | The scheme follows the page's: `wss` under `https` | `db1c1aa` |
| The same URL in the operator panel (`static/panel/api.js`, merged later); it made the workflow fail on `main` | The same fix | `b53300a` |
| `assert` used as a check (Aikido LOW) | Explicit checks | `be10936`, `db506c8` |
| Model weights fetched by branch (bandit B615) | Each known model is fetched by commit; another needs `NAME@COMMIT` | `555cb36` |
| No dependency cooldown (semgrep) | `exclude-newer = "7 days"` in both projects. Needs a uv that reads a relative `exclude-newer` (used: 0.11.30) | `67b4fc3` |
| `get-mediamtx.sh` installed a binary it did not check | A pinned SHA-256 for each platform, checked before install | `bf1142f` |
| A pose datagram from anyone on the wifi raised out of the listener (60 kB nested array, 5000-digit number) or froze the marker (a huge `seq`) | Refused and counted, in `phonepose.py` (since the walk reads the placed pose, `medbot.nav.phone` has no decoder of its own) | `934ba00`, `7804446` |
| The watchdog counted pings as life: when medbot's stop was lost, medbot's pings kept the robot walking | The timeout counts from the last velocity | `d9a848e` |
| The watchdog passed stand/sit on while the robot walked | Dropped while walking, as medbot does | `7d9c2b7` |
| An autopilot callback that raised kept `stop()` from sending, and ended the dead-man's task for good | Logged; the stop goes out; the dead-man keeps running | `2b7f2f1` |
| A subscribe flood starved the vendor's copy of the reports; the last subscriber took the reports from the laptop | At most 64 subscribe reads a step; a subscribed laptop keeps them until it is silent | `edbe449`, `32933a6` |
| Another site could frame medbot's page, and a click there passes the Host/Origin guard | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `no-referrer` | `9f19c14` |
| `/whep` and the alignment route read bodies of any size | 413 above 64 kB, before any route reads it; `/api/stop` is exempt, so a stop always goes out | `320e9b5` |
| A WHEP session ID with a trailing newline passed the check | `\Z` instead of `$` | `421cdd3` |
| A 400-digit integer (under 4096 bytes) raised OverflowError in both pose parsers, gave a 500 in the alignment route, and closed the driving tab's socket | Refused like any other bad value | `4ef4300`, `a052e7d`, `1f119c9` |
| A camera or stream address with a password went into medbot's log and into assess's error message | Logged and raised without the user name and password; `medbot.localize`'s two stream errors too (Aikido 1241658530) | `829a5d2`, `af34ad2`, `dde1437` |
| MediaMTX's API had no password on loopback (Aikido 1241658529). The API can add a path with `runOnInit`, and MediaMTX runs that command: a `text/plain` POST to `127.0.0.1:9997`, which any web page can send with no preflight, ran a command (measured on v1.21.4) | The API needs medbot's password of this run; loopback publishes only on the publisher paths; no CORS answer to any web page. `tests/test_mediamtx_auth.py` runs the real binary when `.tools/mediamtx` is there | `34e2191` |
| A drive socket that failed during its first message kept the robot taken: every later tab got 4409 until a restart (Aikido 1241658533) | The hello goes out inside the `try` whose `finally` lets go | `7719639` |
| `/api/map/image` sent whatever file the loaded map named, also a file swapped after the start (Aikido 1241633922, file read) | Read through `files.checked` (a regular `.png` after links are resolved, map size) and the PNG signature, on each request | `4d0d71c` |

Each fix from the manual review has a test that fails before the fix.

### Aikido, second pass: assess and scripts (2026-11-29)

| Finding | Fix |
|---|---|
| assess opened `https://` and `rtsps://` sources without checking the certificate (a local self-signed HTTPS server was read) | `tls_verify=1` for both; the certificate must be one the system trusts. `rtsp://` (the demo) is as before |
| A token in a URL's query or fragment went into `report.json`, the report's folder name and errors | `public_source()` drops user info, query and fragment |
| A transcript quote could join words from two turns ("Are you bleeding?" + another turn's "Yes") and still count as a source | A quote must be one unbroken run of whole words in one place: the free text, a question, an answer, or a question with its own answer |
| Model text reached the terminal with its control characters (ESC, CR) | Printed with them made visible (`assess/src/assess/terminal.py`); `report.json` keeps the text |
| Model weights could be named by a branch (`NAME@main`) | Only a full 40-character commit; the pinned commits were checked against the Hugging Face API |
| `get-test-media.sh` wrote through a symlink before its checksum check | Refuses a symlinked folder or file; downloads to a `mktemp` file, checks it, then renames it into place |
| `phone-bench.sh` told the user to accept a self-signed certificate warning | Prints the certificate's SHA-256 fingerprint; `assess/PHONE.md` says to compare it before accepting, on a network you control |
| `capture-phone-pose.py`: a nested-JSON datagram ended it; a hello's text wrote control sequences to the terminal; a flood filled the disk | `RecursionError` caught and a per-datagram guard; text printed with control characters made visible; `--max-mb` and `--max-rate` |
| `capture-reports.py`: a flood filled the disk and grew its tables | `--max-mb`, `--max-rate`, at most 64 kinds counted apart |
| `scan-to-map.py`: a crafted PLY asked for billions of histogram bins; a file name with a new line added a YAML key; any path was opened | At most 100,000 bins (2 km of height); the image name written by `yaml.safe_dump`; a regular file only, at most 8 GB; a header's point count checked against the file size |

Follow-up: `load_map` (`src/medbot/mapfile.py`) reads the map's picture only
from the YAML file's folder (or, for a map inside `maps/`, from anywhere in
`maps/`), with links followed, and only a regular file. Before, a YAML file
could name any PNG on the machine (read at start, served by
`/api/map/image`) or a device.

The capture scripts still listen on every interface by default: the phone
and the robot send from the wifi. `--bind` narrows it.

### Aikido's motion findings (2026-11-29)

| Aikido finding | Result | Fix |
|---|---|---|
| Unauthenticated UDP command paths permit unauthorized robot actuation (1241658527) | Fixed: the key is required by default (final pass); port 43893 takes only `lo` and the Jetson, a rule that starts at boot on Cerber (2026-11-29) | Watchdog: `--key-file` (HMAC-SHA256, 16-byte tag, a counter that only goes up, a nonce per watchdog run) is required; `--insecure-no-key` for a bench. `--allow-from` optional. medbot: `MEDBOT_RELAY_KEY_FILE` or `--relay-key-file`, required with `--relay` unless `--relay-insecure`; direct mode needs `--direct-insecure`. The firewall for 43893 (and 8554, 43990) is `onboard/medbot-robot-fw.sh` with its `.service`; Cerber runs the same IPv4 rule set at boot since 2026-11-29 as `medbot-cerber-fw.service`, to be replaced by `medbot-robot-fw` when someone is at the pad (onboard/README.md, "Close port 43893"). Direct mode (no `--relay`) cannot be authenticated: the vendor's format has no room for it |
| Unvalidated UDP traffic refreshes the movement watchdog liveness timer (1241658552) | Fixed | The stop timer counts only from a valid velocity (since `d9a848e`). Now junk also holds no client's place, makes no client, counts for no returning link and gets no ack |
| Failed or partial UDP writes fail open and disable the motion safety guard (1241658555) | Fixed | `Driver`: a failed stop, or a failed write while walking or after some datagrams left, keeps `moving` True (`stop_due`). Stand/sit and autopilots are refused; the watch sends the stop every 100 ms until one leaves in full; shutdown tries 3 times |
| Relay watchdog accepts replayed unauthenticated ACKs as fresh (1241658544) | Fixed: the key is required by default, and with a key an unsigned ack is never taken | With the key: an ack must carry a valid HMAC and the counter of a datagram we sent in the last 2 s, higher than the last one answered. Without the key: an ack must come from the relay's port, and an ack counter seen lately is refused, so a captured ack cannot be sent again. An attacker who can spoof the relay's address can still make new acks without the key |
| Failed watchdog stop clears motion state and suppresses all retries (1241658558) | Fixed | The watchdog sends every frame of the stop also after one fails, keeps the stop due, and sends it again every 100 ms until it goes out in full. Meanwhile no velocity or stand/sit passes and no walk back starts. Shutdown tries 3 times |
| Unbounded subscription UDP drain can starve controller report forwarding (1241658521) | Fixed before (`edbe449`), and more now | At most 64 subscribe datagrams per step (`tests/test_relay_hostile.py`). New: `--subscribe-from` |

None of these were tried on the robot. The tests: `python3 -m unittest onboard/test_watchdog.py`
(`StopRetryTest`, `LivenessTest`, `AllowFromTest`, `KeyTest`), `tests/test_drive_fail_closed.py`,
`tests/test_relay_auth.py`, `tests/test_relay_hostile.py`.

### Aikido, third pass (2026-11-29)

| Aikido finding | Result | Fix |
|---|---|---|
| filelock 4.2.12 in `assess/uv.lock` (5 advisories) | Fixed | `uv lock --upgrade-package filelock`: 4.3.0 |
| av 18.1.1 (AIKIDO-2026-381574, -409945) | Fixed (2026-11-29) | av is gone from assess. `assess/src/assess/frames.py` runs the `ffmpeg` command with an argument list (no shell) and reads RGB pictures from its pipe. No FFmpeg code runs inside assess's process now. `assess/tests/test_ffmpeg_reader.py` keeps av out of the code, `pyproject.toml` and `uv.lock` |
| Command injection via a shell (`nav/odom.py`, bandit B605) | Fixed | `--robot-odom "cmd:..."` runs with no shell: `shlex.split` and `create_subprocess_exec`. `cmd:sh odom.sh` works as before. A bare `\|`, `;`, `&&` or redirect is refused at the start with a sentence; say the shell yourself (`cmd:sh -c '...'`) |
| `assert` as a check: `fleet_auth.py` (2), `links.py`, `recorder.py` (2) | Fixed | Real checks that also hold under `python -O`: a missing Verify provider is a 503 before the session changes; an unknown link state is a `ValueError`; no ffmpeg or no recording folder is a `RuntimeError`. The other two asserts of the same kind in `fleet_auth.py` and `recorder.py` went too |
| SSRF via `fetch(address)`: `panel/drill/index.js`, `panel/scene/perf.js` | Fixed (a browser page: hardening) | Only a same-origin URL is fetched (`new URL(address, location.origin).origin === location.origin`); another host is refused |
| File read: `fleet_scans.py` (the model's GLB) | Fixed | The GLB that `<map>.mesh.json` names, and the points file that `<map>.cloud.json` names, follow the map picture's rule (`mapfile.beside`): inside the map's folder (or `maps/`), links followed, a regular file. Both are served by routes |

The other 12 file-read findings name no path that a request or the network
chooses. They are listed under "False positives".

### Aikido, final pass: secure defaults (2026-11-29)

Aikido grades the defaults, so each fix below is on by default. A bench
that needs the old behaviour says so with an `--…-insecure` flag.

| Aikido finding | Fix | Test |
|---|---|---|
| The planner put the raw start and goal back over the checked route; the walk checked the path from its second point | `Planner.plan` keeps a raw end only if the segment to its neighbour keeps the clearance (`Planner.fits`, exact room from `FloorMap.room`); else the cell's centre. `tight_spot` checks every point, the first too, and `RealWalk.start` checks the stored path before the Follower gets it | `tests/test_nav_planner.py`, `tests/test_nav_walk.py` |
| `get-test-media.sh` wrote straight into `media/` (symlink and race) | Downloads into a private `mktemp -d` folder in `$TMPDIR` (mode 700), checks the SHA-256, then `mv -n` and checks again. Refuses a `media/` that is a symlink, not ours, or group/other-writable, and an existing file with another checksum | `assess/tests/test_get_test_media.py` |
| MediaMTX: loopback could read every path with no password | `mediamtx.yml`: `rtspAuthMethods: [basic]`; `cam`, `phone-mic`, `phone-robot` need `medbot` or the read-only `reader`; loopback has `fake` only. medbot's readers and its `phone-robot` and `phone-robot-ahead` publishers sign in (`video.py`, `voice/rtsp.py`, `recorder.py`, WHEP and voice proxies) | `tests/test_mediamtx_auth.py`, also against the real binary: anonymous and wrong-password DESCRIBE, WHEP and ANNOUNCE get 401 |
| Camera RTSP served with no password beyond loopback (1241658518) | medbot's MediaMTX gives `cam` to no one without a password, on any interface. The robot's own MediaMTX: `/test` for loopback only (the vendor's sender and track app), `/medbot` for others with user `medbot` and a password (`onboard/robot-mediamtx-paths.yml`, put in place by `onboard/robot-camera-auth.sh`), and 8554 behind the boot firewall. medbot reads `rtsp://<host>:8554/medbot` by default with `--camera-pass-file` / `MEDBOT_CAMERA_PASS_FILE` (the password goes to MediaMTX in its environment, never in argv or a log), and refuses a camera beyond loopback with no password unless `--camera-insecure` | `tests/test_mediamtx_auth.py`, `tests/test_camera_auth.py` |
| UDP commands with no authentication by default (1241658527, 1241658544) | Watchdog: no start without `--key-file` unless `--insecure-no-key`. medbot: `--relay` needs the key (`MEDBOT_RELAY_KEY_FILE` / `--relay-key-file`) or `--relay-insecure`; direct mode needs `--direct-insecure`; with a key an unsigned ack is never taken, and the watchdog acks no unsigned datagram. The watchdog stays stdlib-only, Python 3.6+ | `onboard/test_watchdog.py` (`SecureByDefaultTest`), `tests/test_relay_auth.py` |
| Telemetry listeners open to any sender | `--phone-pose` beyond loopback needs `--phone-pose-from` (an error at start); for the live phone `100.64.0.0/10,169.254.0.0/16,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`. `medbot_reports.py`: input on loopback senders by default; another listen address needs `--listen-from` | `tests/test_pose_page.py`, `tests/test_nav_relay.py` |
| `innerHTML` and `document.write` sinks in `places-icons.js`, `menu/icons.js`, `ahead.js`; the "jQuery" finding in `robot/demo.html` | SVG built with `createElementNS` (`static/svg.js`), lookups on own keys only; the other static `innerHTML` in `robot.js`, `menu/tags.js`, `menu/places.js`, `voice/index.js` too; `demo.html` uses `appendChild` and parses its numbers | `tests/test_static_no_markup_sinks.py`, `tests/test_panel_safety.py`; the panel seen in a browser at 1440×900 and 390×844 |

### Aikido, the last three (2026-11-29)

| Aikido finding | Fix | Test |
|---|---|---|
| Secret in `tests/test_mediamtx_auth.py` (base64-encoded Basic authentication) | The test builds the header at run time (`base64.b64encode(f"{user}:{password}".encode())`) from plainly fake values; no literal Basic string is kept | `tests/test_mediamtx_auth.py` |
| medbot pulls the camera from `rtsp://192.168.2.1:8554/test`, and the robot's RTSP has no password (1241658518) | The robot's MediaMTX: `/test` for loopback only, `/medbot` for others with user `medbot` and a password (`onboard/robot-mediamtx-paths.yml`, `onboard/robot-camera-auth.sh`; the paths tried on Cerber by hand, the script not yet run there). medbot: default camera `rtsp://<host>:8554/medbot`; `--camera-pass-file FILE` / `MEDBOT_CAMERA_PASS_FILE` (on the laptop `~/.config/medbot/camera.pass`); a camera beyond loopback with no password needs `--camera-insecure` | `tests/test_camera_auth.py` |
| The vendor controller on UDP 43893 still takes raw frames whenever reachable (1241658527) | 43893, 8554 and 43990 only from `lo` and the Jetson: `onboard/medbot-robot-fw.sh` and `.service` in the repo (on Cerber with `IPV6=off`: no `ip6_tables` module); on Cerber the same IPv4 rule set runs at boot since 2026-11-29 (unit `medbot-cerber-fw.service`), to be replaced by `medbot-robot-fw` when someone is at the pad. Direct mode stays behind `--direct-insecure`. The frames themselves still carry no key: the vendor's format has no room for one | `scripts/test-robot-fw.sh` (Linux containers) |

## False positives

- bandit B104 (bind to all interfaces): each UDP socket marked `# nosec B104` is listen-only and must hear a phone or the robot on the wifi. The reason is on the same line.
- bandit B404, B603 (subprocess): `video.py`, `nav/bench.py`, `localize/bench.py`, `scripts/fake-robot.py`, `assess/src/assess/frames.py` start fixed programs with argument lists, never a shell. In `frames.py` the source is one argument after `-i`.
- bandit B607 (partial path): `localize/bench.py` runs `ffmpeg` from `PATH`, a bench tool on the developer's own machine.
- bandit B311 (`random`): `scripts/fake-robot.py` and `scripts/fake-phone.py` simulate noise and lost datagrams; nothing secret.
- Aikido `AIK_py_LFI` (file read or write), 12 places, 2026-11-29. None of the paths comes from a request:
  - `phonefind.py` `_write`: `finds_dir` / a find id that must parse as a UUID / fixed names (`p1.jpg`, `find.json`); the interview file name is `iv_` and a time.
  - `onboard/medbot_watchdog.py` `read_key`: `--key-file`, the operator's option on the robot.
  - `scripts/scan-to-map.py` `read_ply`: the operator's command line, a regular file only (second pass).
  - `events.py`: `--events FILE`, the operator's option.
  - `localize/camera.py`, `localize/frames.py`, `localize/tagmap.py` `save`: the `medbot.localize` command line or the bench's own folder, through `files.out_path` (a `.yaml` suffix, a regular file).
  - `nav/explore.py` `save`: the bench's own output folder and the fixed name `explored`.
  - `phonescan.py` `/api/scan/map/image`: the picture of a map medbot wrote itself, read through `load_map`, which keeps it in the map's folder.
  - `incidents/folder.py`: `--data-dir` and the fixed name `medbot.lock`.
  - `nav/draw.py` `save`: the bench's or the operator's output path, through `files.out_path`.
  - `voice/interview.py` `save`: the interviews folder and an id made from the start time.
- gitleaks `generic-api-key`, commit `1c15e42`, `assess/tests/test_gemini_provider.py`: `test-key-0123456789`, a placeholder in a test. History is not rewritten.

## What is still open

- **The robot's wifi and SSH credentials, and UDP 43893 open on every interface of the robot.** See the threat model. Owner: #3, and a person at the robot.
- **Anyone on the wifi can move the phone's marker.** A pose with a new session ID becomes the current session and clears the operator's "The phone is here". No spoofing is needed. Holding the current sender while it is fresh would stop the simple case; it was left out because it changes the phone protocol that another worker owns, and a spoofed source address gets around it. The marker never moves the robot.
- **The phone pose and the report relay have no key.** They take only listed senders (`--phone-pose-from`, `--listen-from`, `--subscribe-from`), but a sender inside the list can spoof another one. The watchdog link has a required HMAC since the final pass, and Cerber runs with it.
- **Direct mode** (`--direct-insecure`) sends the vendor's frames straight to port 43893. They cannot carry a key. Only the firewall rule on the robot closes that path (on Cerber at boot since 2026-11-29, `medbot-cerber-fw.service`; the repo's `onboard/medbot-robot-fw.sh` replaces it). Over Tailscale, `onboard/remote/medbot-remote-fw.sh` forwards no 43893, and 8554 and 43990 only from the laptop.
- **MediaMTX's private-network paths have no password.** Any host on a private network may publish `phone-mic` and read `phone-speaker`, `phone-robot` and `phone-robot-ahead` (the phone app has no credentials yet). `cam` and the API stay refused.
- **The `reader` password shows in `ps`** while the recorder runs: ffmpeg takes RTSP credentials only in the URL. It is a read-only user, new each run, on loopback.
- **Smaller leftovers:** `fleet-clips.js` keeps a static `innerHTML` template (no data in it); `scripts/capture-phone-pose.py` still binds `0.0.0.0` (a bench recorder).
- **The ffmpeg command on the Mac has the same two FFmpeg bugs until 9.1.**
  AIKIDO-2026-381574 (`deband`) and AIKIDO-2026-409945 (`dynaudnorm`) are
  heap writes when a running filter is sent a new option. assess dropped
  av, so no lockfile carries them. Its ffmpeg command uses only the
  `showinfo` and `select` filters and sends no filter commands, and it runs
  as its own process. Upgrade Homebrew's ffmpeg to 9.1 when it is out
  (`brew upgrade ffmpeg`).
- **assess's tests are not in the workflow.** Its `uv sync` installs torch, too large for a 5-minute check. Its lockfile is audited. The workflow runs on GitHub's Linux runner; its first runs on `main` failed on the panel's WebSocket URL (fixed, see above).
- **A map whose `medbot_place` matrix holds a 400-digit integer** stops medbot at start with OverflowError (`place_frame`). The map is the operator's own file; it is a crash, not a way in.
- **Framing is forbidden for every page.** An operator screen (#12) that embeds medbot's page needs its origin added to `frame-ancestors`.
- **The robot camera's password: the install script has not run on the robot** (Aikido 1241658518). The paths section (`/test` loopback only, `/medbot` with a password) was tried on Cerber by hand on 2026-11-29; `onboard/robot-camera-auth.sh` ran only against stand-ins. Until it is in place, the robot's `/test` has no password. Over IPv4 the boot firewall (loopback and the Jetson) and the Jetson's forward (the laptop only) keep it in; over IPv6 nothing does: MediaMTX listens on `*:8554`, Cerber's kernel has no `ip6_tables`, and the wifi reaches the camera at the robot's link-local address. The password paths are what close that. On the laptop the password file is `~/.config/medbot/camera.pass`. Anyone with a shell on the motion computer still reads `/test` (loopback).
- **MediaMTX's WebRTC media port (UDP 8189) listens on every interface.** Not changed: video was seen working this way on Cerber. To try at the robot: `webrtcLocalUDPAddress: 127.0.0.1:8189`.

## Continuous checks

`.github/workflows/security.yml` runs on every pull request and every push to
`main`: the root tests and the watchdog's tests; pip-audit on both
lockfiles; gitleaks on the tree and the history; semgrep `p/default`,
bandit and zizmor. A HIGH finding fails it; pip-audit fails on any known
advisory. Every action is pinned to a commit, the token can only read, and
the downloaded gitleaks binary is checked against its SHA-256.

Aikido's own pull-request check is turned on in Aikido's dashboard. It needs
no file in this repo.

For the repo owner, on GitHub: make `security` a required check on `main`
(branch protection), and turn on secret scanning with push protection and
Dependabot alerts where the plan offers them.
