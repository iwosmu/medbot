# Security and privacy audit of the voice work (issue #6), 2026-11-29

**Status: found, not fixed.** These are the findings of an audit of the work
for issue #6 (PR #29, #33, #36, #39, #60), checked against `main` at
`b93da37`. Nothing here has been changed in the code: this file is the list
for whoever takes the security work. The other findings of the same audit
(logic, the panel, the phone's Swift, the documents) were fixed apart from
this, on branch `fix/6-audit`. The scripts were run again on that branch
after those fixes: findings 2, 3 and 8 came out the same.

One thing from the security audit was fixed with the others, because it
lost finds: a find with one bad time (`"ended": 3e11`, or a 400-digit
number) was kept on disk with no interview, no tag and no answer, and the
phone was then told "have". Every time in a find is checked now, and a
find is in place whole or not at all.

How each was checked is said on its line: **ran** (reproduced with a script,
in-process or on a private copy of MediaMTX on other ports; the running
medbot got GET requests only), or **read** (from the code, not run). The
scripts are beside this file; they have this laptop's paths in them and
import `tests/test_phone_find.py` for its helpers.

## Findings, most serious first

### 1. Critical: MediaMTX takes every loopback client with no password, its control API too

- **Where:** `mediamtx.yml`, `authInternalUsers`: the user `any`, no
  password, from `127.0.0.1` and `::1`, with `publish`, `read` and `api`.
  medbot starts MediaMTX with this file as it is (`src/medbot/video.py`,
  `start`). `docs/security.md` says the gateway uses "a fresh private
  credential"; that is not what this file does.
- **Since when:** the setting is older than issue #6 (the camera). Issue #6
  added the sound paths behind it: `phone-mic`, `phone-speaker`,
  `phone-robot`.
- **What it allows:** any web page open in the operator's browser can reach
  `http://127.0.0.1:9997` and `:8889`, around medbot's Host/Origin guard.
  - **Ran**, on a private MediaMTX v1.21.4 with this file and other ports
    (`mediamtx-copy.yml`): `POST /v3/config/paths/add/evil` with
    `Content-Type: text/plain` and a foreign `Origin` (a simple request, no
    preflight), carrying `runOnInit`, answered 200 and **the command ran**.
  - **Ran:** the WHIP preflight for `phone-speaker` answers
    `Access-Control-Allow-Origin` with the foreign origin, and a
    foreign-origin WHEP on `phone-mic` passes. So a foreign page can listen
    to the person and the camera, and publish on `phone-speaker`,
    `phone-robot` or `phone-mic` (which has no `overridePublisher: no`).
  - **Read:** the command inherits medbot's environment, with the two API
    keys when they are set there.
- **Not tested:** in a real browser. Where a browser asks before a page may
  reach the local network, that prompt is the only barrier.
- **Fix:** a user and password made for each run of medbot, given to
  MediaMTX at start and used by medbot's own requests; no anonymous user.
  At the least, take `action: api` from the anonymous user.

### 2. High: "only the phone medbot follows" can be passed by any device on the wifi

- **Where:** `src/medbot/phonefind.py`, `PhoneFind.followed`;
  `src/medbot/phonepose.py`, the tracker's session rule.
- **Ran** (`gate2.py`): one valid pose datagram from the attacker's own
  address with a new session id makes `followed(attacker)` true and the
  real phone's false; it stayed false after 38 more poses from the real
  phone. Replaying one sniffed datagram also passes, and does not disturb
  the session.
- **What that allows** (`find_attacks.py`, ran):
  - a false "Injured person" tag at coordinates of the attacker's choice,
    when the map was made in a saved place (`"map":"relocalized"`, no place
    id): got x=133, y=476;
  - made-up interview files;
  - disk use with no limit: 12 finds, 201 MB, 0.3 s, none refused. There
    is no cap on the number or the bytes of finds;
  - the one `busy` slot held for up to 190 s by one connection (10 s for
    the header, then 20 s for each of nine reads).
- **Fix:** a pairing secret in the find's header, compared in constant
  time; a limit on the number and the bytes of finds kept.

### 3. High: a find overwrites an interview that is already there

- **Where:** the interview's id is `iv_<the UTC second of "started">`
  (`src/medbot/voice/interview.py`, `Interview.__init__`), and the phone
  chooses `started`. `phonefind.py` writes it with `O_TRUNC`.
- **Ran:** an interview file saying "my leg is trapped under a beam" became
  "I am fine. Nobody is hurt." A second find in the same second replaced
  that one again.
- **Read:** two live interviews that start in the same second collide the
  same way.
- **Fix:** name a find's interview by the find's id; create with `O_EXCL`.

### 4. Low: a page of another site can keep a paid interview alive

- **Where:** the guard accepts a request with no `Origin`
  (`src/medbot/app.py`), and `GET /voice/operator/transcript` counts as
  "an operator is there" (`voice/__init__.py`, `transcripts.asked()`).
- **Ran** (`http_attacks.py`): with `Sec-Fetch-Site: cross-site` and no
  Origin it answered 200 and moved the idle clock. An `<img>` on another
  site defeats the 60 s idle end, so the phone's sound keeps going to the
  speech-to-text service.
- **Fix:** refuse `Sec-Fetch-Site: cross-site` in the guard.

### 5. Low: what the model says goes to the voice service as it is

- **Where:** `src/medbot/voice/dialogue.py` (the line), `voice/tts.py`
  (sent as text).
- **Read**, from Gradium's public documentation: its text to speech takes
  `<flush>` and `<break time="…"/>` inside the text. A model talked into
  it could put pauses into a line, during which the phone's microphone is
  not listened to. Not run against the service.
- **Read:** one early `"done": true` (the instructions ask for it on
  "goodbye") ends the questions, and the card then says "Cerber has asked
  its questions".
- **Fix:** take `<…>` out of the line; reword that sentence.

### 6. Low: with `--fleet`, finds are less protected than incidents

- **Read:** `/api/finds` and its pictures need a signed-in medic only;
  `/api/incidents` and `/voice/` need the robot's verification
  (`FLEET_VERIFIED` in `src/medbot/app.py`).
- **Fix:** put `/api/finds` into `FLEET_VERIFIED`.

### 7. Low, privacy: the card does not name Google

- **Read:** the card's note names Gradium only
  (`static/panel/voice/transcript.js`), and the robot's first sentence says
  "goes to the medic". With Gemini on, the words of the person and of the
  medic go to Google as text. The README says so; the page does not.
- **Fix:** one sentence at the "Let Cerber talk" switch.

### 8. Low: the folders `finds/` and `interviews/` are 0755

- **Read / ran:** the files in them are 0600 and each find's own folder is
  0700, but the two folders themselves are made with the default mode, so
  another user of the laptop can list the ids and the times.
- **Fix:** make both 0700.

## Checked and found to hold

- **The guard:** every voice and find route but the two static pages is
  behind it. POSTs with a foreign Origin, `Origin: null`, `localhost:3000`
  or a rebinding Host all got 403; nothing reached MediaMTX and no
  interview started. (ran)
- **The proxy:** `end` and `way` are from a fixed list and `session` must
  match `\A[A-Za-z0-9-]{1,64}\Z`. Eleven tries with traversal, CRLF, `?`
  and `#` got 404. Only `content-type` and `if-match` are passed on. (ran)
- **File names:** medbot names every file. Ids are uuids in one spelling,
  pictures are `pN.jpg`, and the picture route takes names from a fixed
  list, served `no-store` with `nosniff`. (ran)
- **JSON:** 200,000 levels deep and 5,000-digit numbers are refused;
  control and bidi characters are taken out. `<` stays, and reaches no
  HTML. (ran)
- **Keys:** both go in headers only (`x-api-key`, `x-goog-api-key`), never
  in an address. Every raise is `from None`; logs say "set" or "not set".
  One dependency: Gradium's own `message` or close reason (200 letters)
  reaches the card's problem line and the log. (read)
- **The mission log:** every `emit(` carries ids, counts, reasons from a
  fixed list and fixed sentences. No `log.` call carries words. (read)
- **No sound is written anywhere.** (read)
- **The model:** no tools; a line is 320 letters at most; the two flags
  must be the literal `true`; `wants_medic` sets one line on the card and
  one event. (read)
- **The robot:** the voice and find code import nothing that drives, and
  nothing autonomous reads Injured person tags. (read, and the imports
  were loaded and listed)
- **The page:** all text goes in as text. The one `innerHTML` is a fixed
  SVG. (read)
- **MediaMTX's reach:** loopback only, but for the media UDP port 8189
  (known, in `docs/security.md`).

## Already known before this audit

- The phone's pose over UDP has no authentication (`docs/security.md`).
  Finding 2 is what that costs now that finds exist.
- The phone-robot link has no authentication (`docs/phone-robot-link.md`).
- Gradium and Gemini are cloud services (`README.md`).

## The scripts

| File | What it does |
|---|---|
| `find_attacks.py DIR` | attacks on `medbot.phonefind`, in-process, on random ports of 127.0.0.1; writes under DIR only |
| `gate2.py DIR` | the gate: a stranger's own pose, and a replayed one |
| `http_attacks.py DIR` | the guard, cross-site requests and the proxy, on an app of its own with no services behind it; its data folder is DIR |
| `mediamtx-copy.yml` | `mediamtx.yml` with other ports, for a private MediaMTX to try finding 1 on |

Run them from the repository, e.g.
`PYTHONPATH=$PWD/src uv run python docs/security-audit-issue-6/gate2.py /tmp/audit`.
Change the path at the top of each first: they name the laptop they were
written on.
