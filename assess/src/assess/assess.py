"""Assess a found person: pictures plus an optional interview transcript in, findings out.

The model proposes; this code checks. After the model answers:

- an answer that is not the expected JSON gives an assessment with every
  finding "cannot_tell" and the error written down, never a guess;
- a value outside the allowed ones becomes "cannot_tell";
- image ids the model was not given are removed;
- a transcript quote that is not in the transcript is removed;
- a finding left with no source becomes "cannot_tell", and the model's
  reason for it moves to the notes;
- "breathing visible" needs two pictures at different times (or the
  transcript): one still picture cannot show breathing. It is never "no":
  not seeing breathing in a few pictures does not show there is none.

Every change is listed in `notes`. The summary is written by this code from
the checked findings. The model writes no summary: its free text could say
what its findings do not.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import get_args

from PIL import Image

from .evidence import crop
from .find import Box
from .providers.base import LabelledImage, Provider
from .schema import (
    CANNOT_TELL,
    FINDING_NAMES,
    Assessment,
    BoxModel,
    Findings,
    ImageRef,
    ModelInfo,
    Transcript,
)

MAX_SIDE = 1024  # pictures are made no larger than this for the model; the saved source keeps its size
CROP_BELOW = 0.4  # add a close-up when the person fills less than this share of the frame

SYSTEM = """You help a rescue operator. A robot's camera has found a person. You get pictures of the person and, sometimes, the transcript of a short interview with them. You report only what the pictures show and what the transcript says.

Rules:
- You are not there and you cannot examine the person. Do not guess. When the pictures and the transcript do not show something clearly, the value is "cannot_tell". "cannot_tell" is a good answer.
- Every finding that is not "cannot_tell" must name its source: the ids of the pictures in "images", or the exact words from the transcript in "transcript_quote", or both.
- Use only the picture ids you were given.
- First describe each picture in "seen": one sentence with what is visible of the person. Say if the eyes are open or closed, or that you cannot see them. Judge only after that.
- "conscious" is "yes" only with a clear sign: eyes open and looking, a movement made on purpose, or speech in the transcript. Closed eyes and a limp body point to "no". When you cannot see the face, or the signs are unclear, it is "cannot_tell".
- Breathing can be seen only as a change of the chest or belly between pictures taken at different times from the same view. Then "breathing_visible" is "yes". In every other case it is "cannot_tell". It is never "no": a few pictures cannot show that a person does not breathe.
- Other people may be in the pictures. Assess the person the camera found: the one lying, sitting or in need of help, not the helpers.
- "responds" is about the person answering a voice or questions. Without a transcript it is "cannot_tell" unless the pictures clearly show a response.
- "confidence" is how sure you are: "low", "medium" or "high". Leave it null for "cannot_tell".
- "reason" is one short sentence of what is seen or said. No diagnosis, no advice.
- With a transcript: "transcript_quote" copies words from it exactly. When a question got no answer, quote the question. Quote one question or one answer, not several joined.
- Answer with one JSON object and nothing else."""

ANSWER_SHAPE = """The JSON object has these keys, in this order: "seen", "conscious", "responds", "breathing_visible", "bleeding_or_injuries", "position", "trapped".
"seen" is a list with one object per picture id: {"image": picture id, "text": one sentence}.
Each of the next six is an object: {"reason": string, "value": ..., "confidence": "low"|"medium"|"high"|null, "images": [picture ids], "transcript_quote": string or null}.
Allowed values: "yes", "no", "cannot_tell" for "conscious", "responds", "bleeding_or_injuries", "trapped". For "breathing_visible": "yes", "cannot_tell". For "position": "lying", "sitting", "standing", "other", "cannot_tell"."""


@dataclass
class Evidence:
    """One picture of the person, as the assessment gets it."""

    id: str
    image: Image.Image
    frame_index: int
    time_s: float
    person: Box | None = None
    file: str | None = None  # where the source image is kept, relative to the report


def _fit(image: Image.Image) -> Image.Image:
    if max(image.size) <= MAX_SIDE:
        return image
    scale = MAX_SIDE / max(image.size)
    return image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)


def build_images(evidence: list[Evidence]) -> list[LabelledImage]:
    out = []
    for e in evidence:
        out.append(LabelledImage(f"{e.id}, whole frame, taken at {e.time_s:.1f} s", _fit(e.image)))
        if e.person is not None and e.person.area < CROP_BELOW * e.image.width * e.image.height:
            out.append(LabelledImage(f"{e.id}, close-up of the same person at {e.time_s:.1f} s", _fit(crop(e.image, e.person))))
    return out


def build_prompt(evidence: list[Evidence], transcript: Transcript | None) -> str:
    ids = ", ".join(e.id for e in evidence)
    lines = [f"Pictures: {ids}. They are in time order. A close-up has the same id as its whole frame."]
    if len(evidence) < 2:
        lines.append("There is one moment in time only, so breathing cannot be seen.")
    if transcript is not None and not transcript.empty:
        lines.append("Interview transcript, between the lines:\n-----\n" + transcript.as_text() + "\n-----")
    else:
        lines.append("There is no interview transcript.")
    lines.append(ANSWER_SHAPE)
    return "\n\n".join(lines)


def answer_schema(image_ids: list[str]) -> dict:
    """The JSON schema of the model's answer: every key required, and only the given picture ids allowed."""

    def finding(values: list[str]) -> dict:
        return {
            "type": "object",
            # The reason comes first: the model says what it sees before it picks a value.
            "properties": {
                "reason": {"type": "string"},
                "value": {"type": "string", "enum": values},
                "confidence": {"anyOf": [{"type": "string", "enum": ["low", "medium", "high"]}, {"type": "null"}]},
                "images": {"type": "array", "items": {"type": "string", "enum": image_ids}},
                "transcript_quote": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            },
            "required": ["value", "confidence", "images", "transcript_quote", "reason"],
            "additionalProperties": False,
        }

    properties: dict = {
        "seen": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"image": {"type": "string", "enum": image_ids}, "text": {"type": "string"}},
                "required": ["image", "text"],
                "additionalProperties": False,
            },
        }
    }
    for name in FINDING_NAMES:
        allowed = get_args(Findings.model_fields[name].annotation.model_fields["value"].annotation)
        properties[name] = finding(list(allowed))
    return {
        "type": "object",
        "properties": properties,
        "required": ["seen", *FINDING_NAMES],
        "additionalProperties": False,
    }


def extract_json(text: str) -> dict:
    """The first JSON object in the model's text. Models wrap answers in fences or add words around them."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("no JSON object in the model's answer")


_MARKS = re.compile(r"\b[QA]:")


def _norm(s: str) -> str:
    """Words only: case, spacing, punctuation and Q:/A: marks do not count."""
    return re.sub(r"[^\w]+", " ", _MARKS.sub(" ", s), flags=re.UNICODE).strip().casefold()


def transcript_spans(transcript: Transcript | None) -> list[str]:
    """The places a quote may come from, each normalised: the free text, and for each pair
    its question, its answer, and the question followed by its answer."""
    if transcript is None or transcript.empty:
        return []
    spans = [transcript.text]
    for pair in transcript.qa:
        spans += [pair.question, pair.answer, f"{pair.question} {pair.answer}"]
    return [s for s in (_norm(x) for x in spans) if s]


def quote_in(quote: str, spans: list[str]) -> bool:
    """Is the quote one unbroken run of whole words in one place of the transcript?

    Case, spacing and punctuation do not count. Words cannot be left out, and a quote
    cannot join words from two question/answer pairs: "Are you bleeding?" and a "Yes"
    given to another question do not make "Are you bleeding? Yes".
    """
    words = _norm(quote)
    return bool(words) and any(f" {words} " in f" {span} " for span in spans)


LABELS = {
    "conscious": "Conscious",
    "responds": "Responds",
    "breathing_visible": "Breathing seen",
    "bleeding_or_injuries": "Bleeding or injuries",
    "position": "Position",
    "trapped": "Trapped",
}


def summarise(findings: Findings) -> str:
    """One line for the operator, built only from the checked findings."""
    parts = []
    for name in FINDING_NAMES:
        finding = getattr(findings, name)
        if finding.value == CANNOT_TELL:
            parts.append(f"{LABELS[name]}: cannot tell")
        else:
            parts.append(f"{LABELS[name]}: {finding.value} ({finding.confidence} confidence)")
    return ". ".join(parts) + "."


def check(raw: dict, evidence: list[Evidence], transcript: Transcript | None) -> tuple[Findings, list[str]]:
    """Turn the model's object into findings we can stand behind. Returns them and what was changed."""
    notes: list[str] = []
    known = {e.id: e for e in evidence}
    spans = transcript_spans(transcript)
    out: dict = {}
    for name in FINDING_NAMES:
        allowed = get_args(Findings.model_fields[name].annotation.model_fields["value"].annotation)
        item = raw.get(name)
        if not isinstance(item, dict):
            notes.append(f"{name}: missing in the model's answer, set to cannot_tell")
            out[name] = {"value": CANNOT_TELL}
            continue
        value = str(item.get("value", "")).strip().lower().replace(" ", "_")
        if name == "breathing_visible" and value == "no":
            notes.append("breathing_visible: 'no' is not accepted from pictures (not seen is not the same as absent), set to cannot_tell")
            value = CANNOT_TELL
            item = {**item, "reason": ""}
        elif value not in allowed:
            notes.append(f"{name}: value {item.get('value')!r} is not allowed, set to cannot_tell")
            value = CANNOT_TELL
        given = item.get("images") or []
        given = [given] if isinstance(given, str) else [str(i) for i in given if isinstance(i, (str, int))]
        images = [i for i in dict.fromkeys(given) if i in known]
        unknown = [i for i in given if i not in known]
        if unknown:
            notes.append(f"{name}: removed image ids that were not given: {', '.join(unknown)}")
        quote = item.get("transcript_quote")
        quote = quote.strip() if isinstance(quote, str) and quote.strip() else None
        if quote and not quote_in(quote, spans):
            notes.append(f"{name}: removed a transcript quote that is not in the transcript: {quote[:120]!r}")
            quote = None
        confidence = item.get("confidence")
        confidence = confidence.strip().lower() if isinstance(confidence, str) else None
        if confidence not in ("low", "medium", "high"):
            if value != CANNOT_TELL:
                notes.append(f"{name}: no usable confidence from the model, set to low")
            confidence = "low"
        reason = str(item.get("reason") or "").strip()

        if value != CANNOT_TELL and name == "breathing_visible" and not quote:
            times = {known[i].time_s for i in images}
            if len(times) < 2:
                notes.append(f"breathing_visible: rests on fewer than two moments in time, set to cannot_tell (the model said: {reason[:160]!r})")
                value = CANNOT_TELL
                reason = ""
        if value != CANNOT_TELL and not images and not quote:
            notes.append(f"{name}: the model named no valid source, set to cannot_tell (it said {value!r}: {reason[:160]!r})")
            value = CANNOT_TELL
            reason = ""
        if value == CANNOT_TELL:
            confidence = None
        out[name] = {"value": value, "confidence": confidence, "images": images, "transcript_quote": quote, "reason": reason}
    seen = raw.get("seen") if isinstance(raw.get("seen"), list) else []
    out["seen"] = [
        {"image": str(s["image"]), "text": str(s.get("text") or "").strip()}
        for s in seen
        if isinstance(s, dict) and s.get("image") in known
    ]
    findings = Findings.model_validate(out)
    if findings.conscious.value == "no" and findings.responds.value == "yes":
        notes.append("conscious is 'no' but responds is 'yes': these two disagree, look at the pictures and the transcript")
    findings.summary = summarise(findings)
    return findings, notes


def _refs(evidence: list[Evidence]) -> list[ImageRef]:
    return [
        ImageRef(
            id=e.id,
            file=e.file,
            frame_index=e.frame_index,
            time_s=e.time_s,
            width=e.image.width,
            height=e.image.height,
            person=BoxModel(**e.person.to_dict()) if e.person else None,
        )
        for e in evidence
    ]


def assess(evidence: list[Evidence], transcript: Transcript | None, provider: Provider) -> Assessment:
    """A first assessment from the pictures and the transcript.

    Raises ProviderError when the model cannot run. A bad answer does not
    raise: it gives an assessment where every finding is cannot_tell and
    `error` says why.
    """
    if not evidence:
        raise ValueError("no picture of a person to assess")
    started = time.perf_counter()
    text = provider.answer(
        system=SYSTEM,
        prompt=build_prompt(evidence, transcript),
        images=build_images(evidence),
        schema=answer_schema([e.id for e in evidence]),
    )
    elapsed = round(time.perf_counter() - started, 2)
    common = dict(
        images=_refs(evidence),
        transcript_given=transcript is not None and not transcript.empty,
        model=ModelInfo(provider=provider.provider, name=provider.model, licence=provider.licence),
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        elapsed_s=elapsed,
    )
    try:
        findings, notes = check(extract_json(text), evidence, transcript)
    except Exception as e:  # the answer is unusable as a whole
        return Assessment(**common, error=f"the model's answer could not be used: {e}", notes=[f"raw answer: {text[:500]}"])
    return Assessment(**findings.model_dump(), **common, notes=notes)
