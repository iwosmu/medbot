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
  and a firewall rule on the robot (onboard/README.md, step 3).
- **medbot's page**, through medbot on the laptop.
- **The watchdog** (`onboard/medbot_watchdog.py`, not installed yet). It
  passes on only known commands, clamps speed, and stops the robot 500 ms
  after the last velocity. Its UDP has no authentication: a sender on the wifi
  that spoofs the laptop's address is the laptop to it.

What listens on which address:

| Program | Address | Who can reach it | Why |
|---|---|---|---|
| medbot web server and drive WebSocket | `127.0.0.1:8000` (`--port`) | this laptop only | No login. Every route that can move the robot checks Host and Origin, so another web page in this browser cannot drive it. |
| medbot `--phone-pose` | UDP `0.0.0.0:<port>` unless `HOST:PORT` is given | anyone on the wifi | The phone is another device on the wifi; it must reach the laptop. Since `fb45acf` it sends one small ack a second back to at most 4 senders whose poses decode. A spoofed pose buys at most one ack a second to the spoofed address for 10 minutes: a low-rate reflector, not an amplifier. **A pose never reaches the driver**: it moves the marker on the map, nothing else. The walk by itself (bench only, not wired into the app) does steer on the placed pose: once it is wired, a spoofed pose could steer a walk. |
| MediaMTX (started by medbot) | RTSP `127.0.0.1:8554`, WebRTC `127.0.0.1:8889`, API `127.0.0.1:9997`; WebRTC media UDP `:8189` | loopback; the media port on every interface | Its users are allowed from `127.0.0.1` and `::1` only. The media port needs a session's ICE credentials. |
| Watchdog, on the robot | UDP `0.0.0.0:43990` | anyone on the wifi | medbot on the laptop sends to it. |
| Report relay, on the robot | UDP `127.0.0.1:43897` in; subscribe on `0.0.0.0:43899` | anyone on the wifi can subscribe | The reports are not secret from the wifi. Since this pass, a subscribed laptop keeps them until it stops asking. |
| Walking bench (`medbot.nav`) | UDP `0.0.0.0` for reports and phone poses | anyone on the wifi | Bench only; not started by medbot's page. |
| `assess/scripts/phone-bench.sh` | HTTPS `:8899` and WebRTC media UDP `:8199`, user `phone` with a random password, may publish to `phone` only; RTSP `127.0.0.1:8564` (all interfaces only with `PHONE_BENCH_APP=1`) | the wifi, with the password | A phone publishes its camera to it. |

When the operator works from another place (#3, #12), medbot must listen
beyond loopback. Then it needs TLS (the page already uses `wss` when it is
served over `https`), a login, and the Host/Origin list made from the real
address. None of that exists yet.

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
| A WHEP session ID with a trailing newline passed the check | `\Z` instead of `# Security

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
  and a firewall rule on the robot (onboard/README.md, step 3).
- **medbot's page**, through medbot on the laptop.
- **The watchdog** (`onboard/medbot_watchdog.py`, not installed yet). It
  passes on only known commands, clamps speed, and stops the robot 500 ms
  after the last velocity. Its UDP has no authentication: a sender on the wifi
  that spoofs the laptop's address is the laptop to it.

What listens on which address:

| Program | Address | Who can reach it | Why |
|---|---|---|---|
| medbot web server and drive WebSocket | `127.0.0.1:8000` (`--port`) | this laptop only | No login. Every route that can move the robot checks Host and Origin, so another web page in this browser cannot drive it. |
| medbot `--phone-pose` | UDP `0.0.0.0:<port>` unless `HOST:PORT` is given | anyone on the wifi | The phone is another device on the wifi; it must reach the laptop. Since `fb45acf` it sends one small ack a second back to at most 4 senders whose poses decode. A spoofed pose buys at most one ack a second to the spoofed address for 10 minutes: a low-rate reflector, not an amplifier. **A pose never reaches the driver**: it moves the marker on the map, nothing else. The walk by itself (bench only, not wired into the app) does steer on the placed pose: once it is wired, a spoofed pose could steer a walk. |
| MediaMTX (started by medbot) | RTSP `127.0.0.1:8554`, WebRTC `127.0.0.1:8889`, API `127.0.0.1:9997`; WebRTC media UDP `:8189` | loopback; the media port on every interface | Its users are allowed from `127.0.0.1` and `::1` only. The media port needs a session's ICE credentials. |
| Watchdog, on the robot | UDP `0.0.0.0:43990` | anyone on the wifi | medbot on the laptop sends to it. |
| Report relay, on the robot | UDP `127.0.0.1:43897` in; subscribe on `0.0.0.0:43899` | anyone on the wifi can subscribe | The reports are not secret from the wifi. Since this pass, a subscribed laptop keeps them until it stops asking. |
| Walking bench (`medbot.nav`) | UDP `0.0.0.0` for reports and phone poses | anyone on the wifi | Bench only; not started by medbot's page. |
| `assess/scripts/phone-bench.sh` | HTTPS `:8899` and WebRTC media UDP `:8199`, user `phone` with a random password, may publish to `phone` only; RTSP `127.0.0.1:8564` (all interfaces only with `PHONE_BENCH_APP=1`) | the wifi, with the password | A phone publishes its camera to it. |

When the operator works from another place (#3, #12), medbot must listen
beyond loopback. Then it needs TLS (the page already uses `wss` when it is
served over `https`), a login, and the Host/Origin list made from the real
address. None of that exists yet.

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
 | `421cdd3` |
| A 400-digit integer (under 4096 bytes) raised OverflowError in both pose parsers, gave a 500 in the alignment route, and closed the driving tab's socket | Refused like any other bad value | `4ef4300`, `a052e7d`, `1f119c9` |
| A camera or stream address with a password went into medbot's log and into assess's error message | Logged and raised without the user name and password | `829a5d2`, `af34ad2` |

Each fix from the manual review has a test that fails before the fix.

## False positives

- bandit B104 (bind to all interfaces): each UDP socket marked `# nosec B104` is listen-only and must hear a phone or the robot on the wifi. The reason is on the same line.
- bandit B404, B603 (subprocess): `video.py`, `nav/bench.py`, `localize/bench.py`, `scripts/fake-robot.py` start fixed programs with argument lists, never a shell.
- bandit B607 (partial path): `localize/bench.py` runs `ffmpeg` from `PATH`, a bench tool on the developer's own machine.
- bandit B311 (`random`): `scripts/fake-robot.py` and `scripts/fake-phone.py` simulate noise and lost datagrams; nothing secret.
- gitleaks `generic-api-key`, commit `1c15e42`, `assess/tests/test_gemini_provider.py`: `test-key-0123456789`, a placeholder in a test. History is not rewritten.

## What is still open

- **The robot's wifi and SSH credentials, and UDP 43893 open on every interface of the robot.** See the threat model. Owner: #3, and a person at the robot.
- **Anyone on the wifi can move the phone's marker.** A pose with a new session ID becomes the current session and clears the operator's "The phone is here". No spoofing is needed. Holding the current sender while it is fresh would stop the simple case; it was left out because it changes the phone protocol that another worker owns, and a spoofed source address gets around it. The marker never moves the robot.
- **No authentication on our UDP protocols** (phone pose, watchdog, report relay). A sender on the wifi can spoof the phone or the laptop. The wifi password is the only gate, and today it is the vendor's. A shared key (an HMAC on each datagram) would close this; it changes the phone app and the watchdog together.
- **av stays on 18.1.1** until PyAV releases a 19.x with the same fixes.
- **The workflow has not run on GitHub yet.** Each step ran in a fresh clone on macOS, with `main` merged in (root tests: 372 passed in 126 s); GitHub's runner is Linux. assess's tests are not in it: its `uv sync` installs torch, too large for a 5-minute check. Its lockfile is audited.
- **A map whose `medbot_place` matrix holds a 400-digit integer** stops medbot at start with OverflowError (`place_frame`). The map is the operator's own file; it is a crash, not a way in.
- **Framing is forbidden for every page.** An operator screen (#12) that embeds medbot's page needs its origin added to `frame-ancestors`.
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
