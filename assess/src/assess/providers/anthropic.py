"""Claude through the Anthropic API. The second provider, for when a cloud model is allowed.

Know what this does before you use it: the pictures of the person leave this
machine and go to a third party, and it needs internet, which the robot's
wifi does not have. It is never the default.

NOT RUN YET: there is no API key. Written from the SDK's documentation.
"""

from __future__ import annotations

import base64
import io

from .base import LabelledImage, ProviderError

DEFAULT_MODEL = "claude-opus-5-5"


def _jpeg_b64(image) -> str:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=90)
    return base64.standard_b64encode(buffer.getvalue()).decode("ascii")


class AnthropicProvider:
    provider = "anthropic"
    licence = None  # a hosted service, not a licensed model

    def __init__(self, model: str = DEFAULT_MODEL, *, max_tokens: int = 16000):
        try:
            import anthropic
        except ImportError as e:
            raise ProviderError("the cloud provider needs the anthropic package: run `uv sync --extra cloud`") from e
        self.model = model
        self.max_tokens = max_tokens
        try:
            # The key comes from the environment (ANTHROPIC_API_KEY) or an `ant auth login` profile.
            self._client = anthropic.Anthropic()
        except Exception as e:  # no key, a broken profile: say it, do not crash
            raise ProviderError(f"no Anthropic client: {type(e).__name__}: {e}") from e

    def answer(self, *, system: str, prompt: str, images: list[LabelledImage], schema: dict) -> str:
        import anthropic

        content: list[dict] = []
        for item in images:
            content.append({"type": "text", "text": f"{item.label}:"})
            content.append(
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(item.image)}}
            )
        content.append({"type": "text", "text": prompt})
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}},
                # If a safety classifier declines the request, the API runs it again on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise ProviderError("the Anthropic API key is missing or not valid") from e
        except anthropic.PermissionDeniedError as e:
            raise ProviderError(f"the Anthropic API key may not do this: {e.message}") from e
        except anthropic.NotFoundError as e:
            raise ProviderError(f"no such model: {self.model}") from e
        except anthropic.RateLimitError as e:
            raise ProviderError("the Anthropic API is rate limiting this key, try again later") from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"the Anthropic API answered {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("no connection to the Anthropic API (the robot's wifi has no internet)") from e
        except Exception as e:  # anything else, such as an argument this SDK version does not take
            raise ProviderError(f"the Anthropic call failed: {type(e).__name__}: {e}") from e
        if response.stop_reason == "refusal":
            raise ProviderError("the model declined to answer this request")
        if response.stop_reason == "max_tokens":
            raise ProviderError("the model's answer was cut off (max_tokens)")
        text = next((block.text for block in response.content if block.type == "text"), None)
        if text is None:
            raise ProviderError("the model sent no text")
        return text
