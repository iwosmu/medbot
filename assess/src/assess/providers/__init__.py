"""The vision-language models the assessment can use. One interface (base.Provider), chosen by name.

No provider is the default on purpose: without one, nothing is assessed and
nothing is made up.
"""

from __future__ import annotations

from .base import LabelledImage, Provider, ProviderError

NAMES = ("mlx", "gemini", "anthropic")


def get(name: str, model: str | None = None, timeout: float | None = None) -> Provider:
    """The provider by name. `timeout` is seconds to wait for one answer; only gemini has it."""
    if name == "gemini":
        from .gemini import GeminiProvider

        options: dict = {}
        if model:
            options["model"] = model
        if timeout is not None:
            options["timeout_s"] = timeout
        return GeminiProvider(**options)
    if timeout is not None and name in NAMES:
        raise ProviderError(f"the {name} provider has no timeout")
    if name == "mlx":
        from .mlx import MLXProvider

        return MLXProvider(model) if model else MLXProvider()
    if name == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider(model) if model else AnthropicProvider()
    raise ProviderError(f"no provider {name!r}: choose one of {', '.join(NAMES)}")


__all__ = ["NAMES", "LabelledImage", "Provider", "ProviderError", "get"]
