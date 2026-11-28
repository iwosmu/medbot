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
   stream (PyAV).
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
   - a transcript quote that is not in the transcript → removed;
   - a finding left with no source → `cannot_tell`;
   - "breathing seen" needs pictures from two moments, and is never "no":
     a few pictures cannot show that a person does not breathe;
   - "conscious: no" next to "responds: yes" → flagged in `notes`.

   Each change is written to `notes`. The one-line `summary` is built by
   the code from the checked findings; the model writes none.

## Set up

```bash
cd assess
uv sync --extra local          # the detector and the local model's runtime (Apple Silicon)
./scripts/get-test-media.sh    # test video into media/, 110 MB, not committed
uv run pytest                  # 58 tests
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
```

Reports go to `reports/<time>-<name>/`, which git ignores:

| File | What |
|---|---|
| `report.json` | everything below |
| `images/f000264.jpg` | a source frame, as the camera sent it. Nothing is drawn on it. |
| `boxes/f000264.jpg` | a copy of each evidence frame with the boxes drawn, for people |

`assess run` needs `--provider`. With no provider, no person, or a model
that cannot load, the report's `assessment` is `null` and
`assessment_note` says why. It never writes a made-up assessment. Exit
codes: 0 done, 2 wrong use, 3 no person found, 4 not assessed.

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

provider = providers.get("mlx")                       # loads the model once; keep it
result = assess([Evidence(id="img1", image=pil_image, frame_index=0, time_s=0.0)],
                Transcript(text="…", qa=[{"question": "Can you hear me?", "answer": "Yes."}]),
                provider)
result.position.value, result.position.images, result.notes
```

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
| Assess, cloud | Claude (`--provider anthropic`) | a paid service, needs an API key | **not run: no key** |

Licences were read from each model's Hugging Face card on 2026-11-28.
Ultralytics YOLO, the usual first choice for detection, is AGPL-3.0; that
is why it is not used. Other parts: Transformers (Apache-2.0), PyTorch
(BSD-3), Pydantic (MIT), PyAV (BSD-3). PyAV's wheel carries its own FFmpeg.
That build reports "LGPL version 3 or later" (`python -m av --version`)
and is built with libx264 and libx265, which are GPL libraries. Nobody
checked what that means for giving this to others; check it before you do.

**Why local is the default.** The robot's wifi has no internet, so a cloud
model cannot be reached during a mission without a second uplink. And
pictures of a casualty are health data: with the local model they stay on
the laptop. The cloud provider sends them to a third party. It is behind
the same interface (`src/assess/providers/base.py`), was written from the
SDK's documentation, and has never run.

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
of the pictures, not a medical truth.

| Model | Findings matching | Wrong with "high" confidence | Time per assessment | Peak memory |
|---|---|---|---|---|
| Qwen3.5 9B 4-bit | 36 of 36 | 0 | 15 to 19 s | 7.8 GB |
| Gemma 4 12B 4-bit | 35 of 36 | 1 | 17 to 21 s | 8.5 GB |

Peak memory is what MLX reported for one assessment, each model alone in
its own process.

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
- **Speed.** 15 to 20 s per assessment. Fine for a report, too slow for
  live use.
- **A live stream is read in one thread.** If detection were slower than
  the stream, frames would queue up. At 15 frames a second against 2
  sampled per second it holds.
- The one-line summary and the prompt are English.

## Not tried

- The iPhone, and anything on the robot or its wifi ([PHONE.md](PHONE.md)).
- The cloud provider (no key).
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
| `src/assess/providers/` | The models: `mlx` (local), `anthropic` (cloud, not run). |
| `src/assess/transcript.py` | Reads the interview. |
| `src/assess/report.py` | Runs it all and writes the report. |
| `src/assess/cli.py` | The command line. |
| `scripts/get-test-media.sh` | Fetches the test video. |
| `scripts/compare-models.py`, `compare/cases.json` | The model comparison. |
| `scripts/phone-bench.sh`, `phone/` | The phone-stream bench. |
| `PHONE.md` | The phone stream: steps, what was proven, the change for `mediamtx.yml`. |
