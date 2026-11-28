"""The first assessment of a person: what the report says, and what it may not say.

Every finding has the same shape: a value, how sure the model says it is,
the images it rests on, the words of the transcript it rests on, and one
sentence of what was seen. "cannot_tell" is a valid value for every finding.
A finding with any other value must name a source; the code checks this and
does not trust the model for it (see assess.py).

This is help for a human. It does not replace one.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1"

DISCLAIMER = (
    "A first assessment made by a model from camera pictures and, when given, an interview transcript. "
    "It helps a human and does not replace one. Check every finding against its source image."
)

CANNOT_TELL = "cannot_tell"

YesNo = Literal["yes", "no", "cannot_tell"]
Posture = Literal["lying", "sitting", "standing", "other", "cannot_tell"]
# Breathing has no "no". A few pictures can show breathing; they cannot show that there is none.
Seen = Literal["yes", "cannot_tell"]
# What the model says about itself. It is not a measured probability.
Sureness = Literal["low", "medium", "high"]


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str
    confidence: Sureness | None = Field(
        default=None, description="How sure the model says it is. None when the value is cannot_tell."
    )
    images: list[str] = Field(default_factory=list, description="Ids of the images this finding rests on.")
    transcript_quote: str | None = Field(
        default=None, description="The words of the transcript this finding rests on, copied exactly."
    )
    reason: str = Field(default="", description="One short sentence: what is seen or said.")


class YesNoFinding(Finding):
    value: YesNo = CANNOT_TELL


class PostureFinding(Finding):
    value: Posture = CANNOT_TELL


class SeenFinding(Finding):
    value: Seen = CANNOT_TELL


class Picture(BaseModel):
    """What the model says it sees in one picture, before it judges anything."""

    image: str
    text: str


class Findings(BaseModel):
    """The part a model fills in. Its JSON schema is what the model is asked to follow."""

    model_config = ConfigDict(extra="forbid")

    conscious: YesNoFinding = Field(default_factory=YesNoFinding, description="Is the person conscious (eyes open, moving on purpose, talking)?")
    responds: YesNoFinding = Field(default_factory=YesNoFinding, description="Does the person respond to voice or to questions?")
    seen: list[Picture] = Field(default_factory=list, description="What the model says each picture shows. Written before the findings.")
    breathing_visible: SeenFinding = Field(default_factory=SeenFinding, description="Was breathing seen (the chest or belly moves between pictures)? Not seen is cannot_tell, never no.")
    bleeding_or_injuries: YesNoFinding = Field(default_factory=YesNoFinding, description="Is bleeding or an injury visible, or does the person report one?")
    position: PostureFinding = Field(default_factory=PostureFinding, description="The person's posture.")
    trapped: YesNoFinding = Field(default_factory=YesNoFinding, description="Is the person trapped or pinned by something?")
    summary: str = Field(default="", description="One line for the operator. Written by code from the checked findings, not by the model.")


FINDING_NAMES = ("conscious", "responds", "breathing_visible", "bleeding_or_injuries", "position", "trapped")


class BoxModel(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float


class ImageRef(BaseModel):
    """One source image of the assessment. `file` is relative to the report's directory."""

    id: str
    file: str | None = None
    frame_index: int
    time_s: float
    width: int
    height: int
    person: BoxModel | None = Field(default=None, description="The detected person the model was pointed at.")


class ModelInfo(BaseModel):
    provider: str
    name: str
    licence: str | None = None


class Assessment(Findings):
    schema_version: str = SCHEMA_VERSION
    disclaimer: str = DISCLAIMER
    images: list[ImageRef] = Field(default_factory=list)
    transcript_given: bool = False
    model: ModelInfo | None = None
    created_at: str = ""
    elapsed_s: float | None = None
    error: str | None = Field(default=None, description="Set when the model's answer could not be used at all.")
    notes: list[str] = Field(default_factory=list, description="What the code changed in the model's answer, and why.")


class QA(BaseModel):
    question: str
    answer: str = ""


class Transcript(BaseModel):
    """The interview. Plain text, a list of question/answer pairs, or both."""

    text: str = ""
    qa: list[QA] = Field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.text.strip() and not self.qa

    def as_text(self) -> str:
        parts = []
        if self.text.strip():
            parts.append(self.text.strip())
        for pair in self.qa:
            answer = pair.answer.strip() or "(no answer)"
            parts.append(f"Q: {pair.question.strip()}\nA: {answer}")
        return "\n\n".join(parts)
