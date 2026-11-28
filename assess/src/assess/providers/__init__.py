"""The vision-language models the assessment can use. One interface (base.Provider), chosen by name.

No provider is the default on purpose: without one, nothing is assessed and
nothing is made up.
"""

from __future__ import annotations

from .base import LabelledImage, Provider, ProviderError

NAMES = ("mlx", "anthropic")


def get(name: str, model: str | None = None) -> Provider:
    if name == "mlx":
        from .mlx import MLXProvider

        return MLXProvider(model) if model else MLXProvider()
    if name == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider(model) if model else AnthropicProvider()
    raise ProviderError(f"no provider {name!r}: choose one of {', '.join(NAMES)}")


__all__ = ["NAMES", "LabelledImage", "Provider", "ProviderError", "get"]
