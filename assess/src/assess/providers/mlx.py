"""A vision-language model on this Mac, through mlx-vlm (MIT). The default provider.

Nothing leaves the machine. After the weights are fetched once, it needs no
network: the local copy is used first, because the robot's wifi has no internet.
The answer is held to the JSON schema while it is generated (llguidance).
"""

from __future__ import annotations

from ..pins import is_commit
from .base import LabelledImage, ProviderError

# Chosen from scripts/compare-models.py on six cases (see the README). Gemma 4 12B is the other one tried.
DEFAULT_MODEL = "lmstudio-community/Qwen3.5-9B-MLX-4bit"

# Read from each model's Hugging Face card. A model not listed here is reported with no licence.
LICENCES = {
    "lmstudio-community/gemma-4-12B-it-MLX-4bit": "Apache-2.0",
    "lmstudio-community/gemma-4-12B-it-MLX-8bit": "Apache-2.0",
    "lmstudio-community/Qwen3.5-9B-MLX-4bit": "Apache-2.0",
    "lmstudio-community/Qwen3.5-9B-MLX-8bit": "Apache-2.0",
}


# The weights are fetched by commit, not by branch, so a changed upload on the hub is not loaded unseen.
# Read from each model's Hugging Face page (revision main) on 2026-11-28.
REVISIONS = {
    "lmstudio-community/gemma-4-12B-it-MLX-4bit": "f45bda5639cf187cd5f127a5484813f5f1e3a6ad",
    "lmstudio-community/gemma-4-12B-it-MLX-8bit": "f74b9a78b9c0347e0f765d9cce7ed08a80079f33",
    "lmstudio-community/Qwen3.5-9B-MLX-4bit": "b455506b0f574c74616dbcd56879bde38fafcff3",
    "lmstudio-community/Qwen3.5-9B-MLX-8bit": "950e0459b483aec4324437bc5d45cf446b2d67bd",
}


def model_and_revision(model: str) -> tuple[str, str]:
    """"name" from REVISIONS, or "name@commit" for any other model. Raises ProviderError."""
    name, _, revision = model.partition("@")
    revision = revision or REVISIONS.get(name, "")
    if not revision:
        raise ProviderError(f"{name} has no pinned revision: give it as {name}@<commit> (see the model's page on Hugging Face)")
    if not is_commit(revision):
        raise ProviderError(f"{name}@{revision}: give the full 40-character commit, not a branch or a tag")
    return name, revision


class MLXProvider:
    provider = "mlx"

    def __init__(self, model: str = DEFAULT_MODEL, *, max_tokens: int = 1200):
        try:
            from huggingface_hub import snapshot_download
            from mlx_vlm import load
        except ImportError as e:
            raise ProviderError("the local model needs mlx-vlm: run `uv sync --extra local` (Apple Silicon only)") from e
        name, revision = model_and_revision(model)
        self.model = model
        self.licence = LICENCES.get(name)
        self.max_tokens = max_tokens
        self.last_stats: dict = {}
        try:
            try:
                path = snapshot_download(name, revision=revision, local_files_only=True)
            except Exception:  # not fetched yet
                path = snapshot_download(name, revision=revision)
            self._model, self._processor = load(path)
        except Exception as e:
            raise ProviderError(f"could not load {model}: {type(e).__name__}: {e}") from e

    def answer(self, *, system: str, prompt: str, images: list[LabelledImage], schema: dict) -> str:
        from mlx_vlm import generate
        from mlx_vlm.prompt_utils import apply_chat_template
        from mlx_vlm.structured import build_json_schema_logits_processor

        # Each picture comes right after its label, so the model can tell which id it is looking at.
        content: list[dict] = []
        for item in images:
            content.append({"type": "text", "text": f"{item.label}:"})
            content.append({"type": "image"})
        content.append({"type": "text", "text": prompt})
        messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        try:
            formatted = apply_chat_template(
                self._processor, self._model.config, messages, num_images=len(images), enable_thinking=False
            )
            tokenizer = getattr(self._processor, "tokenizer", self._processor)
            result = generate(
                self._model,
                self._processor,
                formatted,
                image=[item.image for item in images],
                max_tokens=self.max_tokens,
                temperature=0.0,
                enable_thinking=False,
                logits_processors=[build_json_schema_logits_processor(tokenizer, schema)],
                verbose=False,
            )
        except Exception as e:
            raise ProviderError(f"{self.model} failed to answer: {type(e).__name__}: {e}") from e
        self.last_stats = {
            "prompt_tokens": result.prompt_tokens,
            "generation_tokens": result.generation_tokens,
            "generation_tps": round(result.generation_tps, 1),
            "peak_memory_gb": round(result.peak_memory, 2),
        }
        return result.text
