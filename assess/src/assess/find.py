"""Find people in a picture: boxes with confidence.

The detector is RT-DETRv2 (Apache-2.0 code and weights, trained on COCO),
run through Hugging Face Transformers on this machine. After the weights are
fetched once, it needs no network. Only the "person" class is kept.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import torch
from PIL import Image

# Pinned, so every machine runs the same weights.
DEFAULT_MODEL = "PekingU/rtdetr_v2_r50vd"
DEFAULT_THRESHOLD = 0.5


@dataclass(frozen=True)
class Box:
    """A person in the picture. Pixels of the source image, origin top left."""

    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float  # the detector's score for "person", 0 to 1

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)


def pick_device(name: str | None = None) -> str:
    if name:
        return name
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _cached_revision(model: str) -> str | None:
    """The commit of the weights in the local cache, for the report."""
    try:
        from huggingface_hub import try_to_load_from_cache

        path = try_to_load_from_cache(model, "config.json")
        parts = str(path).split("/snapshots/")
        return parts[1].split("/")[0] if isinstance(path, str) and len(parts) == 2 else None
    except Exception:
        return None


class PersonDetector:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        revision: str | None = None,
        device: str | None = None,
        threshold: float = DEFAULT_THRESHOLD,
    ):
        from transformers import AutoImageProcessor, AutoModelForObjectDetection

        self.model_id = model
        self.threshold = threshold
        self.device = pick_device(device)

        def load(cls):
            # The local copy first: on the robot's wifi there is no internet.
            try:
                return cls.from_pretrained(model, revision=revision, local_files_only=True)
            except OSError:
                return cls.from_pretrained(model, revision=revision)

        self.processor = load(AutoImageProcessor)
        self.model = load(AutoModelForObjectDetection).to(self.device).eval()
        self.revision = revision or _cached_revision(model)
        ids = [i for i, label in self.model.config.id2label.items() if label.lower() == "person"]
        if not ids:
            raise ValueError(f"{model} has no 'person' class")
        self.person_id = int(ids[0])
        self.last_ms = 0.0

    @torch.inference_mode()
    def detect(self, image: Image.Image) -> list[Box]:
        """People in one RGB image, most confident first."""
        start = time.perf_counter()
        inputs = self.processor(images=image, return_tensors="pt").to(self.device)
        outputs = self.model(**inputs)
        sizes = torch.tensor([[image.height, image.width]], device=self.device)
        found = self.processor.post_process_object_detection(outputs, target_sizes=sizes, threshold=self.threshold)[0]
        boxes = []
        for score, label, xyxy in zip(found["scores"].tolist(), found["labels"].tolist(), found["boxes"].tolist()):
            if int(label) != self.person_id:
                continue
            x1, y1, x2, y2 = xyxy
            boxes.append(
                Box(
                    x1=round(max(0.0, x1), 1),
                    y1=round(max(0.0, y1), 1),
                    x2=round(min(float(image.width), x2), 1),
                    y2=round(min(float(image.height), y2), 1),
                    confidence=round(float(score), 4),
                )
            )
        boxes.sort(key=lambda b: b.confidence, reverse=True)
        self.last_ms = (time.perf_counter() - start) * 1000
        return boxes

    def warm_up(self) -> None:
        """The first run on a device is slow. Do it before timing anything."""
        self.detect(Image.new("RGB", (640, 480)))
