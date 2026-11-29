# assess

Find a person in video and give a first, structured assessment of their
state. The bench part of [issue #5](https://github.com/iwosmu/medbot/issues/5):
a module and a command line. It is not joined to the medbot page yet.

**The assessment helps a human. It does not replace one.** A model looks at
a few pictures and, when given, an interview transcript. It can be wrong,
and it says "high confidence" when it is wrong. Every finding names its
source picture so that a person can check it.

Status, 2026-11-28, all on one Mac (M5 Pro, 48 GB), with staged and
everyday test video, no robot and no phone:

- **Find** runs on real video and on a live RTSP stream.
- **Assess** runs end to end with a local model. No key, no account, no
  network after the first download.
- **Gemini** is the model the team chose for the assessment (#12). It ran
  against a live account with an API key: the model list, the test clip,
  and the six comparison cases. The Vertex AI path has not run with real
  credentials. See [Gemini](#gemini).
- **Phone stream:** the MediaMTX side is proven from this Mac. The iPhone
  step is not tried. See [PHONE.md](PHONE.md).

## How it works

```
 video file or RTSP ──► frames ──► person detector ──► boxes per frame, source images kept
                                        │
                        4 pictures, spread over time, sharp, with a person
                                        │
        interview transcript ──►  vision-language model  ──► the model's answer (JSON)
              (optional)                                           │
                                                 checked by code, see below
                                                                   │
                                              report.json + images/ + boxes/
```

1. **Frames.** One frame every 0.5 s of stream time, from a file or a
   stream. The `ffmpeg` command reads it, as its own process: it decodes,
   keeps one frame per step, and sends the kept ones to assess as RGB
   pictures. assess links no FFmpeg library.
2. **Find.** RT-DETRv2 marks people: a box and a confidence for each. Each
   frame with a person is saved as it came from the camera.
3. **Evidence.** Up to four of those frames are chosen: spread over time,
   not blurred, the person large and sure. In each, the "main person" is
   the box with the highest confidence times size.
4. **Assess.** The model gets the pictures, each with an id (`img1`…), and
   the transcript. It must first describe each picture, then give six
   findings.
5. **Check.** The code does not trust the model's answer:
   - an answer that is not the expected JSON → every finding `cannot_tell`
     and `error` says why;
   - a value outside the allowed ones → `cannot_tell`;
   - a picture id that was not given → removed;
   - a transcript quote that is not one unbroken run of words in one place
     of the transcript (the free text, or one question with its own answer)
     → removed. A quote cannot leave out words ("not") or join a question
     to the answer of another question;
   - a finding left with no source → `cannot_tell`;
   - "breathing seen" needs pictures from two moments, and is never "no":
     a few pictures cannot show that a person does not breathe;
   - "conscious: no" next to "responds: yes" → flagged in `notes`.

   Each change is written to `notes`. The one-line `summary` is built by
   the code from the checked findings; the model writes none.
6. **Print.** The terminal shows the model's text with control characters
   made visible (`\x1b`, `\n`): a model's answer cannot move the cursor,
   clear the screen or fake a line. `report.json` keeps the text as it came.

A stream address is written into the report and into errors without its
user name, password, query and fragment, so a token in `?key=...` stays
out. An `https://` or `rtsps://` source must show a certificate this
machine trusts (on macOS, the keychain), for its host; else assess does
not open it. The demo's `rtsp://` streams on loopback or the tailnet have
no TLS and open as before.

Model weights are fetched by commit. A model that is not in the code's
list needs `NAME@COMMIT` with the full 40-character commit; a branch or a
tag (`@main`) is refused, because it can move to other weights.

## Set up

```bash
brew install ffmpeg                    # assess reads video with the ffmpeg command
cd assess
uv sync --extra local --extra gemini   # the detector, the local model's runtime (Apple Silicon), Google's SDK
./scripts/get-test-media.sh    # test video into media/, 110 MB, not committed; downloads into a private folder in $TMPDIR, checks the checksum, then moves; refuses a media/ that is a symlink or group/other-writable
uv run pytest                  # 120 tests; the 41 Gemini tests are skipped without --extra gemini
```

The first run fetches the weights from Hugging Face into its cache: the
detector (0.2 GB) and the local model (6 GB). Do it before you join the
robot's wifi: that network has no internet. After that, nothing here needs
a network (checked with `HF_HUB_OFFLINE=1`).

## Run

```bash
# people only: boxes, source images, speed
uv run assess find media/save-a-life-cymru.webm --start 9 --max-seconds 12

# find, then assess, with the interview
uv run assess run media/save-a-life-cymru.webm --start 9 --max-seconds 12 \
    --provider mlx --transcript examples/transcript.example.json

# a live stream: it has no end, so say when to stop
uv run assess run rtsp://127.0.0.1:8564/phone --max-seconds 20 --provider mlx

# assess again a report that find wrote, e.g. after the interview is done
uv run assess reassess reports/<name> --provider mlx --transcript interview.json

# the same with Gemini: needs a credential and internet, sends the pictures to Google
uv run assess run media/save-a-life-cymru.webm --start 9 --max-seconds 12 --provider gemini --timeout 60
uv run assess models --provider gemini     # the models the account can use, from the live API
```

Reports go to `reports/<time>-<name>/`, which git ignores:

| File | What |
|---|---|
| `report.json` | everything below |
| `images/f000264.jpg` | a source frame, as the camera sent it. Nothing is drawn on it. |
| `boxes/f000264.jpg` | a copy of each evidence frame with the boxes drawn, for people |

`assess run` needs `--provider`. With no provider, no person, or a model
that cannot load or cannot answer, the report's `assessment` is `null`
and `assessment_note` says why. It never writes a made-up assessment. A
report that already has a usable assessment keeps it when a new one fails;
the note then says why the new one was not made. Exit codes: 0 done,
2 wrong use, 3 no person found, 4 not assessed (or, for `assess models`,
the list could not be fetched).

All options: `uv run assess find --help`.

## The report

`report.json`, shortened:

```json
{
  "schema_version": "1",
  "source": "media/save-a-life-cymru.webm",
  "find": {
    "detector": {"model": "PekingU/rtdetr_v2_r50vd", "revision": "2824940…", "licence": "Apache-2.0", "device": "mps", "threshold": 0.5},
    "frames_sampled": 24, "frames_with_person": 24,
    "speed": {"detect_ms_median": 64.5, "detect_ms_p95": 66.7, "decode_ms_per_sampled_frame": 1.9, "wall_s": 1.68}
  },
  "frames": [
    {"index": 264, "time_s": 11.011, "image": "images/f000264.jpg", "sharpness": 7.9,
     "boxes": [{"x1": 212.5, "y1": 268.5, "x2": 812.3, "y2": 717.2, "confidence": 0.9399}]}
  ],
  "evidence": [{"id": "img1", "file": "images/f000264.jpg", "frame_index": 264, "time_s": 11.011, "person": {"…": "the main person's box"}}],
  "transcript": null,
  "assessment": {
    "seen": [{"image": "img2", "text": "A man with a beard is lying on the floor, eyes closed, …"}],
    "conscious": {"value": "no", "confidence": "high", "images": ["img2", "img3", "img4"], "transcript_quote": null, "reason": "Eyes are closed and no movement or speech is observed."},
    "responds": {"value": "cannot_tell", "confidence": null, "images": [], "transcript_quote": null, "reason": "…"},
    "breathing_visible": {"value": "cannot_tell", "…": "…"},
    "bleeding_or_injuries": {"value": "cannot_tell", "…": "…"},
    "position": {"value": "lying", "confidence": "high", "images": ["img1", "img2", "img3", "img4"], "…": "…"},
    "trapped": {"value": "cannot_tell", "…": "…"},
    "summary": "Conscious: no (high confidence). Responds: cannot tell. Breathing seen: cannot tell. …",
    "images": [{"id": "img1", "file": "images/f000264.jpg", "…": "…"}],
    "transcript_given": false,
    "model": {"provider": "mlx", "name": "lmstudio-community/Qwen3.5-9B-MLX-4bit", "licence": "Apache-2.0"},
    "elapsed_s": 15.62, "error": null, "notes": [],
    "disclaimer": "A first assessment made by a model … It helps a human and does not replace one. …"
  },
  "assessment_note": null
}
```

Boxes are pixels of the source image, origin top left. The six findings
(`src/assess/schema.py`):

| Finding | Values |
|---|---|
| `conscious` | `yes`, `no`, `cannot_tell` |
| `responds` (to voice or questions) | `yes`, `no`, `cannot_tell` |
| `breathing_visible` | `yes`, `cannot_tell` |
| `bleeding_or_injuries` (seen, or reported in the interview) | `yes`, `no`, `cannot_tell` |
| `position` | `lying`, `sitting`, `standing`, `other`, `cannot_tell` |
| `trapped` | `yes`, `no`, `cannot_tell` |

`cannot_tell` is valid for every finding. The issue lists "trapped" as a
position; here it is its own finding, because a person can lie and be
trapped. Each finding has `confidence` (`low`, `medium`, `high`; `null`
for `cannot_tell`), `images` (ids of the pictures it rests on),
`transcript_quote` (the words it rests on) and `reason` (one sentence).

To show a finding on a page: take each id in its `images`, look it up in
`assessment.images`, and show that `file` next to the claim.

### In Python

```python
from assess import providers
from assess.assess import Evidence, assess
from assess.schema import Transcript

provider = providers.get("mlx")                       # loads the model once; keep it. Or providers.get("gemini", timeout=60)
result = assess([Evidence(id="img1", image=pil_image, frame_index=0, time_s=0.0)],
                Transcript(text="…", qa=[{"question": "Can you hear me?", "answer": "Yes."}]),
                provider)
result.position.value, result.position.images, result.notes
```

## Gemini

`--provider gemini` sends the assessment to Google's Gemini through the
official `google-genai` SDK (`src/assess/providers/gemini.py`). It gets the
same pictures, the same prompt and the same answer schema as the local
model, and the same checks run on its answer.

### What leaves the laptop

- **Sent to Google:** the evidence pictures of the person (up to four
  frames, plus a close-up of each when the person is small; JPEG, longest
  side 1024 px), the label and time of each picture, the prompt, and the
  interview transcript when one is given.
- **Not sent:** the video, the other frames, the boxes, the report.
- These are pictures of a casualty: health data. This README does not say
  what Google keeps or for how long. Nobody here read the terms for the
  account in use. Read them before any real use.
- **It needs internet. The robot's wifi has none.** In a mission the laptop
  needs a second link (a phone hotspot or cable) next to the robot's wifi.
  This was not tried.

### When to use the local model instead

Use `--provider mlx` when there is no internet, when the pictures must not
leave the laptop, or when Gemini answers with an error (quota, a block, a
timeout). The local model needs no key and no network. Nothing switches
over by itself: a failed Gemini call writes a note and exit code 4, and a
person runs the command again with `--provider mlx`.

### The credential

One of two, read from the environment. Nothing is read from a file.

```bash
# (a) an API key, Gemini Developer API. Here from the macOS Keychain, so it is in no file:
export GEMINI_API_KEY="$(security find-generic-password -s gemini-api-key -a "$USER" -w)"

# (b) Vertex AI, with application-default credentials:
gcloud auth application-default login
export GOOGLE_GENAI_USE_VERTEXAI=true GOOGLE_CLOUD_PROJECT=<project> GOOGLE_CLOUD_LOCATION=<location>
```

- When `GOOGLE_GENAI_USE_VERTEXAI` is `true`, Vertex AI is used, even if a
  key is set too.
- `GOOGLE_API_KEY` is not read. The SDK would prefer it over
  `GEMINI_API_KEY`; this provider passes the key itself so that cannot
  happen.
- With neither set, the provider says which variables to set, the report
  gets that text as `assessment_note`, and the exit code is 4.
- The key is never printed. It is removed from every error text before the
  text goes to the screen or the report.

### The model

With `--provider gemini`, new assessments start with `gemini-4-neon`.
If Google returns 404 (model unavailable) or 503 (service unavailable), the
provider tries `gemini-4-hydrogen` once within the remaining request timeout.
After a successful fallback, subsequent assessments using that provider instance
use Hydrogen. Each report names the model that answered. Use `--model NAME`
to pin the model for an individual run. From this directory, `uv run assess models --provider gemini`
lists the models the current credential can access and their supported actions.
Look for `models/gemini-4-neon` with `generateContent` before a live demo.

The November 28 comparison measured `gemini-4-hydrogen` and
`gemini-3.8-flash`. Hydrogen matched 36 of 36 findings across six staged
cases in 10 to 21 seconds each. Flash matched 30 of 30 across five cases in
16 to 19 seconds each, and the sixth request timed out. Neon has no result
in that comparison. The full results appear under **Assess** below.

### Time and errors

`--timeout S` gives up after about S seconds (default 60). The provider
shares this budget between the Neon request and any Hydrogen fallback. The timeout covers HTTP calls: the search for Vertex AI credentials is not in it and took 9 s here
when there were none. The time per assessment is printed and is `elapsed_s` in the report; the
tokens used are printed after it.

Each of these gives a note, exit code 4 and no assessment. None of them
gives a finding:

| What happens | The note says |
|---|---|
| No credential, or Vertex AI variables missing | which variables to set |
| Key not valid, or not allowed | Google's own message, with its code |
| Quota or rate limit (429) | "quota or rate limit reached" |
| Unknown model (404) | to run `assess models --provider gemini` |
| No answer in time | "no answer … within S s" |
| No network | "no connection to the Gemini API" |
| Request or answer blocked by a filter | the block reason |
| Answer cut off, or empty | which of the two |

An answer that is text but not the expected JSON is handled like for every
model: with no earlier assessment in the report, every finding is
`cannot_tell` and `error` says why (exit code 0); with an earlier usable
assessment, that one is kept and the note says why.

### Which API

The provider calls `client.models.generate_content` with
`response_json_schema`. Google's documentation (2026-11-28) calls this
API "legacy, fully supported" and recommends the newer Interactions API.
The provider does not use that one, for three reasons: it stores each
request on Google's side unless told not to; its error classes are not
public in SDK 3.6.1; and how it reports a blocked answer is not
documented clearly enough to write the error handling without a live call.
Each call was checked against the installed SDK (google-genai 3.6.1) and
the documentation. No temperature is sent: Google says the current models
ignore it and a later release will refuse it.

### What was seen, and what was not

Seen on 2026-11-28 with a real API key (an event lab account, paid tier):

- `assess models --provider gemini`: 28 models, including the Hydrogen model used in this run.
- `assess run` on the test clip (the CPR clip, seconds 9 to 21,
  `gemini-4-hydrogen`): an assessment in 11.1 s. Google accepted the
  answer schema; the answer needed no change by the checks (no notes).
  It said: conscious no (high), responds cannot_tell, breathing
  cannot_tell, bleeding or injuries no (medium), position lying (high),
  trapped no (high). It used 9,456 prompt tokens, 1,247 thinking tokens
  and 431 answer tokens.
- The comparison, six cases, two Gemini models: see "Assess" under "What
  was seen". 11 of 12 calls gave an assessment.
- One real error: `gemini-3.8-flash` on the street case got
  `504 DEADLINE_EXCEEDED` from Google after 58.5 s. It became the note
  "the Gemini API did not answer in time", a "not assessed" row, and the
  run went on.

Seen the same day without a credential, with the real SDK and the real
network, on the test clip's report:

- No credential: the note names the variables, exit code 4, `assessment`
  stays `null`.
- A made-up key: Google answered `400 INVALID_ARGUMENT: API key not valid`
  in 0.3 s, for both `assess models` and `assess reassess`. So the
  request, with its pictures, is accepted by the SDK and reaches Google.
- `--timeout 0.02`: "no answer … within 0.02 s (ConnectTimeout)".
- A dead proxy (`HTTPS_PROXY` to a closed port), to stand in for no
  network: "no connection to the Gemini API (ConnectError)". The wifi was
  not switched off.
- Vertex AI variables set, no `gcloud` login: "found no application-default
  credentials", after 9 s of the SDK looking for them.
- The comparison with no credential: a "not run" row for Gemini, and the
  script ends normally.

**Not seen:**

- Vertex AI with real credentials. Only the API key path ran.
- A quota error, a blocked request or answer, a cut-off or empty answer,
  and an answer that does not fit the schema. Google sent none of these
  in 13 calls. These paths run in the tests only, against a fake client
  fed with the SDK's own response and error classes.
- Losing the network in the middle of a call, and a second internet link
  next to the robot's wifi.
- Anything but staged test video: see "Limits".
- What the calls cost. The account is shared and its billing was not
  read.

## The transcript, and the open join with the interview (#6)

The interview app's output format is not fixed yet. So this takes the
loosest useful input (`src/assess/transcript.py`):

- a `.txt` file: plain text;
- a `.json` file: `{"text": "…", "qa": [{"question": "…", "answer": "…"}]}`,
  both keys optional. A bare list of pairs works too, and `q`/`a` as keys.
  An empty answer means the person did not answer.

Example: `examples/transcript.example.json`. **Open:** when #6 fixes its
format, map it in `transcript.py`. Not handled yet: who said what when
there are more than two speakers, times of the answers, the language (the
prompt is English; a Polish transcript was not tried).

## Models and licences

| Part | Model | Licence | Runs |
|---|---|---|---|
| Find | RT-DETRv2 R50 (`PekingU/rtdetr_v2_r50vd`, revision `2824940…`) | Apache-2.0, code and weights (model card). Trained on COCO. | here, PyTorch on the Mac's GPU |
| Assess, default | Qwen3.5 9B, 4-bit MLX build (`lmstudio-community/Qwen3.5-9B-MLX-4bit`) | Apache-2.0 (model card) | here, mlx-vlm (MIT) |
| Assess, also tried | Gemma 4 12B, 4-bit MLX build (`lmstudio-community/gemma-4-12B-it-MLX-4bit`) | Apache-2.0 (model card) | here, `--model …` |
| Assess, the team's choice | Gemini (`--provider gemini`, default `gemini-4-neon`) | a paid service of Google, needs a credential. SDK: google-genai (Apache-2.0) | at Google. The November 28 benchmark used Hydrogen and Flash |
| Assess, cloud | Claude (`--provider anthropic`) | a paid service, needs an API key | **not run: no key** |

Licences were read from each model's Hugging Face card on 2026-11-28.
Ultralytics YOLO, the usual first choice for detection, is AGPL-3.0; that
is why it is not used. Other parts: Transformers (Apache-2.0), PyTorch
(BSD-3), Pydantic (MIT). Video is read by the `ffmpeg` command, which is
not part of this package: assess runs it as a separate program and links
none of it. Homebrew's build is GPL version 3 or later (`ffmpeg -L`). Until
2026-11-29 assess used PyAV, whose wheel bundles FFmpeg; it was dropped for
two memory-safety advisories with no fixed release.

**Which model when.** The team decided on 2026-11-28 that Gemini does the
assessment (#12) and the local Qwen model is the fallback for when there
is no internet. No provider is the default in the code: `--provider` must
be given, so nobody sends pictures to Google without saying so. The
robot's wifi has no internet, so Gemini needs a second link during a
mission. Pictures of a casualty are health data: with the local model they
stay on the laptop; with Gemini or Claude they go to a third party. All
three sit behind one interface (`src/assess/providers/base.py`). The
local one and Gemini have run; Claude has not.

## What was seen

### Find

Test video: see "Test media" below. Detector on the Mac's GPU (MPS), frames
1280×720, one frame every 0.5 s.

| Video | Sampled frames | With a person | Detector, median / p95 | Whole run |
|---|---|---|---|---|
| CPR training clip, 6 min 39 s | 797 | 651 | 64 ms / 67 ms | 54 s |
| Street, 19 s | 36 | 36 | 65 ms / 71 ms | 2.6 s |
| CPR clip with the smaller RT-DETRv2 R18 | 797 | 524 | 33 ms / 36 ms | 29 s |
| Live RTSP from MediaMTX, H.264, 20 s | 40 | 38 | 99 ms / 120 ms | 20.7 s |

So about 15 frames a second for the detector alone; decoding costs 1 to 2
ms per sampled frame. On the live stream the encoder ran on the same Mac,
which slowed the detector.

What the boxes showed, looking at the pictures:

- The man lying on the floor, filmed from above, is found when most of his
  body is in view, with confidence 0.9 and more.
- Not found: a close-up of only a torso and hands.
- Most of the 146 frames with no person are text cards and the end titles,
  where there is no person to find. But some blurred text cards with
  people faintly behind them got a box.
- Helpers' arms and legs at the picture's edge get their own boxes.
- In the street every frame has 13 to 18 boxes.

No numbers on accuracy: nobody labelled the frames.

### Assess

`scripts/compare-models.py` runs each model on the same six cases
(`compare/cases.json`): three moments of the CPR clip, the street, and two
of them again with a transcript. The accepted answers are our own reading
of the pictures, not a medical truth. Gemini is the third model in it and
runs only when a credential is set. The table is one run of each model on
2026-11-28.

| Model | Findings matching | Wrong with "high" confidence | Time per assessment | Peak memory |
|---|---|---|---|---|
| Qwen3.5 9B 4-bit (local) | 36 of 36 | 0 | 13 to 17 s | 7.8 GB |
| Gemma 4 12B 4-bit (local) | 35 of 36 | 1 | 17 to 21 s | 8.5 GB |
| Gemini 4 Hydrogen (Google) | 36 of 36 | 0 | 10 to 21 s, mean 14 s | none here |
| Gemini 3.8 Flash (Google) | 30 of 30; one case not assessed (504 after 58.5 s) | 0 | 16 to 19 s | none here |

Peak memory is what MLX reported for one assessment, each model alone in
its own process, in an earlier run. Gemini's time includes the network
from this laptop on the event's wifi.

Gemini 4 Hydrogen was no faster than the local Qwen model here (both 14 s
mean) and matched the same number of findings. It differed in one way: it
said "no" for bleeding and for trapped where Qwen said `cannot_tell`.
Both count as accepted answers in `cases.json`.

Read these numbers with care:

- **The prompt was written while looking at these same clips.** The first
  prompt made Gemma say "conscious: yes, eyes open" with high confidence
  about the man whose eyes are closed. The prompt was changed until that
  stopped. So this is not an independent test, and six cases cannot rank
  models.
- Gemma's one miss: with the same pictures plus a transcript of unanswered
  questions, it switched to "conscious: yes, eyes open, looking at the
  camera", again with high confidence.
- Qwen says `cannot_tell` more often (bleeding, trapped). We counted that
  as acceptable.
- **Both say "high" nearly every time.** The confidence is the model's own
  word. It is not measured and here it told us nothing.
- All of it is staged: an actor, good light, a camera held above him.
  Nothing here is a real casualty, a sitting or trapped person, blood, a
  dark room, dust, or the robot's low camera.

## Limits

- **Not a medical device, and not tested as one.** No claim here goes
  beyond "this is what the model said about these test pictures".
- **A model's "high confidence" can be wrong.** See above.
- **Breathing is almost always `cannot_tell`.** The model sees four still
  pictures seconds apart. It cannot see a chest move. A real answer needs
  video analysis, which is not built.
- **"Breathing seen: yes" has a weak check.** The code asks only for two
  pictures from different moments. They can be from different camera
  angles, where nothing can be compared. No model said "yes" here, so
  this path was seen only in tests.
- **The pictures a finding names are the model's own claim.** The code
  checks that the ids exist, not that the picture shows what the finding
  says. Seen: "bleeding: yes" from the transcript, with all four pictures
  named although none shows blood.
- **A transcript can colour what the model "sees".** Seen: with a
  transcript about a hurt leg, the model described a picture as "his left
  leg appears to be injured". Nothing in the picture shows that.
- **Findings can disagree.** Seen: "conscious: no" with "responds: yes"
  when the transcript and the pictures did not fit together. The code
  flags it in `notes` and changes nothing.
- **Who is "the person"?** There is no tracking. With several people in
  view, the main person can change between pictures, and it can be a
  helper: seen once, where the helper's box was larger than the
  casualty's. The model is told to assess the one who needs help.
- **The detector knows people from everyday photos (COCO).** People lying,
  partly hidden or seen from odd angles are found less often. Small or
  far-away people were not tried.
- **Speed.** 15 to 20 s per assessment with the local model, 10 to 21 s with Gemini. Fine for a report, too slow for
  live use.
- **A live stream is read in one thread.** If detection were slower than
  the stream, frames would queue up. At 15 frames a second against 2
  sampled per second it holds.
- The one-line summary and the prompt are English.

## Not tried

- The iPhone, and anything on the robot or its wifi ([PHONE.md](PHONE.md)).
- Gemini through Vertex AI with real credentials, and Gemini models other
  than the two in the table.
- A lower thinking level for Gemini, which could cut the time (1,200 to
  3,400 thinking tokens per assessment were seen).
- A second internet link next to the robot's wifi.
- The Claude provider (no key).
- The 8-bit builds of both models, and larger models. One flag away:
  `--model lmstudio-community/Qwen3.5-9B-MLX-8bit`.
- A real interview transcript from #6, and Polish.
- Linux or a machine without Apple Silicon: find should run (PyTorch, CPU
  or CUDA); the local model will not (MLX).

## Open, for whoever joins this to the page

- Show the phone's stream on the page (changes in `mediamtx.yml` and
  `src/medbot/video.py`, listed in [PHONE.md](PHONE.md)).
- Draw the boxes over the live video, and show each finding next to its
  source image.
- Run find on the robot's camera path as well as the phone's. Mark the
  person on the map (#1): this module gives a box in the picture, not a
  place in the room.
- Keep the model loaded between assessments (`providers.get` once).
- Reports hold pictures of people. Decide where they are kept and for how
  long before any real use.

## Test media

Fetched by `scripts/get-test-media.sh` from Wikimedia Commons, with
checksums. Not in git.

| File | Source | Author | Licence |
|---|---|---|---|
| `save-a-life-cymru.webm` | [Save a Life Cymru - Training video](https://commons.wikimedia.org/wiki/File:Save_a_Life_Cymru_-_Training_video.webm) | Welsh Government | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0) |
| `calle-preciados.ogv` | [Calle preciados](https://commons.wikimedia.org/wiki/File:Calle_preciados.ogv) | OsvaldoGago (www.fotografar.net) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0) |

In git: `tests/data/lying-person.jpg`, one frame of the first video made
smaller (20 KB), same licence, credited in `tests/data/SOURCE.md`. The
first video is a staged first-aid lesson with an actor.

## Layout

| Path | What |
|---|---|
| `src/assess/frames.py` | Frames from a file or a stream. |
| `src/assess/find.py` | The person detector. |
| `src/assess/evidence.py` | Which pictures an assessment rests on. |
| `src/assess/schema.py` | The assessment: findings, values, the transcript. |
| `src/assess/assess.py` | The prompt, and the checks on the model's answer. |
| `src/assess/providers/` | The models: `mlx` (local), `gemini` (Google), `anthropic` (cloud, not run). |
| `src/assess/transcript.py` | Reads the interview. |
| `src/assess/report.py` | Runs it all and writes the report. |
| `src/assess/cli.py` | The command line. |
| `scripts/get-test-media.sh` | Fetches the test video. |
| `scripts/compare-models.py`, `compare/cases.json` | The model comparison. |
| `scripts/phone-bench.sh`, `phone/` | The phone-stream bench. |
| `PHONE.md` | The phone stream: steps, what was proven, the change for `mediamtx.yml`. |
