"""What a vision-language model must do for the assessment: one call.

A provider gets the instructions, the pictures with their labels, and the
JSON schema of the answer. It returns the model's text. It does not parse,
repair or judge the answer: assess.py does that the same way for every model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from PIL import Image


@dataclass
class LabelledImage:
    label: str  # shown to the model right before the picture, e.g. "img2, whole frame, t=3.5 s"
    image: Image.Image


class ProviderError(RuntimeError):
    """The model could not be reached or could not run. Not: the model answered badly."""


class Provider(Protocol):
    provider: str  # "mlx", "gemini", "anthropic"
    model: str  # the model's name as the provider knows it
    licence: str | None

    def answer(self, *, system: str, prompt: str, images: list[LabelledImage], schema: dict) -> str: ...
