# The phone's camera in MediaMTX

Issue #5 tapes an iPhone to the robot. Its camera must reach MediaMTX, next
to the robot's own camera, so the medbot page can show both the same way
(WebRTC, see `mediamtx.yml` and `src/medbot/video.py`).

**State: the MediaMTX side is proven from this Mac. The iPhone step is not
tried.** Nobody held a phone during this work. Everything under "On the
phone" is what should happen, not what was seen.

## The way we chose

The phone opens a page in Safari and publishes its camera over WHIP
(WebRTC). MediaMTX serves that page itself at `/phone/publish`. No app to
install, and the stream arrives in the format the medbot page already plays.

What it needs:

- **The same network.** The phone and the laptop must reach each other. On
  a mission that is the robot's wifi, which has no internet. Not tried:
  whether that wifi lets two clients talk to each other.
- **HTTPS.** A phone's browser gives a page the camera only over HTTPS.
  The bench makes a self-signed certificate for the laptop's address. The
  phone warns once. Before you accept, compare the certificate's SHA-256
  fingerprint with the one the script prints. A self-signed certificate
  proves nothing by itself: another machine on the wifi can show its own.
  Use the bench only on a network you control.
- **A password.** The laptop now listens on the network, so publishing
  needs the user `phone` and a password. That user can publish to the path
  `phone` and nothing else. It cannot read any stream.
- **Two open ports on the laptop:** TCP 8899 (the page and the handshake)
  and UDP 8199 (the video). On this Mac the firewall is off. With it on,
  macOS asks once to allow MediaMTX.

## On the laptop

```bash
./scripts/get-mediamtx.sh            # in the repo root, once
cd assess
./scripts/phone-bench.sh             # prints the address, the user and the password
```

It starts its own MediaMTX on ports 8564 (RTSP), 8899 (WebRTC, HTTPS),
9987 (API) and 8199 (video), so it runs next to medbot. The key, the
certificate and the password are made once in `assess/certs/`, which git
ignores. A new certificate is made when the laptop's address changes.

Then, with the phone publishing:

```bash
uv run assess find rtsp://127.0.0.1:8564/phone --max-seconds 20     # people in the phone's picture
open https://127.0.0.1:8899/phone                                   # watch it in a browser
```

## On the phone (not tried)

1. Join the same wifi as the laptop.
2. Settings → Display & Brightness → Auto-Lock → Never. iOS stops the
   camera when the screen locks or Safari leaves the foreground.
3. In Safari, open the address the script printed:
   `https://<mac-ip>:8899/phone/publish`.
4. Safari says the connection is not private. Tap "Show Details" and open
   the certificate. Compare its SHA-256 fingerprint with the one the script
   printed. If they differ, stop: another machine answered, and it would get
   the password. If they match, tap "visit this website".
5. Give the user `phone` and the password.
6. Allow the camera. Choose the back camera in "video device". Tap **publish**.

Known unknowns, to check first with a phone in hand:

- Does Safari give the camera to a page behind a certificate you accepted
  by hand? If not, the certificate must be installed and trusted on the
  phone (AirDrop `assess/certs/server.crt`, install the profile, then
  Settings → General → About → Certificate Trust Settings).
- Which codec Safari sends. H.264 and AV1 were read here; VP8 was not tried.
- How long the phone holds the stream: heat, battery, wifi roaming.

## The other way: an app that publishes RTSP

If Safari does not hold up, a camera app that publishes RTSP (for example
Larix Broadcaster) needs no HTTPS and no browser in the foreground. Start
the bench with RTSP open to the network:

```bash
PHONE_BENCH_APP=1 ./scripts/phone-bench.sh
```

and point the app at `rtsp://phone:<password>@<mac-ip>:8564/phone` (TCP).
No app was tried. The password crosses the network in the clear with RTSP.

## What was seen on this Mac (2026-11-28)

MediaMTX v1.21.4 from `phone-bench.sh`. Every request below went to the
laptop's network address, not to 127.0.0.1, so it took the path a phone
takes through the login check. The video is the test clip from
`scripts/get-test-media.sh`.

| Check | Result |
|---|---|
| Publish with no password, or a wrong one | 401 |
| User `phone` publishes to `phone` | accepted |
| User `phone` publishes to another path (`fake`) | 401 |
| User `phone` reads `phone` | 401 |
| The API from the network address | connection refused |
| Plain HTTP on 8899 | 400 |
| The certificate, checked against itself (`curl --cacert`), for the network address and for 127.0.0.1 | valid |
| **WHIP from ffmpeg** (H.264, certificate checked, `Authorization: Bearer phone:<password>`) | path `phone` ready, H.264 1280×720 |
| **WHIP from MediaMTX's publish page** in headless Chromium (fake camera fed with the test clip, HTTPS, basic login; the test script told the browser to ignore certificate errors, gave it the login, and granted the camera) | `isSecureContext` true, POST 201, path ready, AV1 + Opus |
| Read back over the API (`/v3/paths/get/phone`) | `ready: true`, the tracks above |
| Read back over RTSP (`ffprobe rtsp://127.0.0.1:8564/phone`) | H.264 1280×720; AV1 for the browser's stream |
| Read back over WHEP (MediaMTX's reader page in a second browser) | video 1280×720, playing, time moving |
| `assess find` on the RTSP stream | a person in 38 of 40 sampled frames (ffmpeg's stream, 20 s), 20 of 20 (browser's stream, run with `--max-seconds 15`) |
| RTSP publish from the network address with the password (`PHONE_BENCH_APP=1`) | path ready, H.264 1280×720; without the password 401 |
| The password set from the environment (`MTX_AUTHINTERNALUSERS_1_PASS`) | works; the value in the file is then ignored |

Limits of this proof:

- The publisher and the server were the same machine. The video itself
  went over the loopback address (ICE picked `127.0.0.1:8199`). A phone
  uses the network address; that leg was not exercised by another device.
- Chromium is not Safari, and this Chromium was helped. The test script
  told it to ignore certificate errors, typed the login for it, and
  granted the camera with no prompt. So **no browser has checked this
  certificate**, and no person has gone through the warning, the login
  box and the camera prompt. curl and ffmpeg did check the certificate.
  Whether Safari gives the camera after a hand-accepted warning is the
  main open question.
- ffmpeg 9 refuses a self-signed certificate and has no working option to
  trust one for WHIP. `SSL_CERT_FILE=certs/server.crt` in its environment
  does it.

## The change for `mediamtx.yml`

Not made: `mediamtx.yml` belongs to medbot. This is the difference between
it and `phone/mediamtx.phone.template.yml`, without the moved ports:

```yaml
webrtcAddress: :8889             # was 127.0.0.1:8889: the phone must reach it
webrtcEncryption: yes            # new: HTTPS, or the phone gets no camera
webrtcServerKey: <path>/server.key      # new
webrtcServerCert: <path>/server.crt     # new

authInternalUsers:
  - user: any                    # unchanged: this laptop may do everything
    pass:
    ips: ["127.0.0.1", "::1"]
    permissions:
      - action: publish
      - action: read
      - action: api
  - user: phone                  # new: from the network, publish to "phone" only
    pass: "set-by-medbot"        # medbot sets the real one: env MTX_AUTHINTERNALUSERS_1_PASS
    ips: []
    permissions:
      - action: publish
        path: phone

paths:
  phone:                         # new
    source: publisher
```

What follows from it for medbot, for whoever joins this to the page:

- With `webrtcEncryption: yes`, MediaMTX's whole WebRTC listener speaks
  HTTPS. `src/medbot/video.py` must then call
  `https://127.0.0.1:8889/<path>/whep` and trust the certificate
  (`httpx` with `verify=<path>/server.crt`; the certificate names
  127.0.0.1). Seen here with curl, not with medbot.
- `video.py` has one path, `cam`. The page needs a second video that asks
  for `phone`.
- medbot should make the key, the certificate and the password (what
  `phone-bench.sh` does now) and show the phone's address on the page.
- If the HTTPS change to the one MediaMTX is not wanted: run a second
  MediaMTX for the phone only (this bench as it is) and let the first one
  pull from it with `paths: phone: source: rtsp://127.0.0.1:8564/phone`.
  Not tried.
