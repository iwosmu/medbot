"""The cloud provider's error paths, with a fake client. Nothing here calls the real API: it has never run."""

import pytest

from assess.providers.base import ProviderError

anthropic = pytest.importorskip("anthropic")

from assess.providers.anthropic import AnthropicProvider  # noqa: E402


class FakeClient:
    def __init__(self, error):
        outer = self

        class Messages:
            def create(self, **kwargs):
                outer.kwargs = kwargs
                raise error

        class Beta:
            messages = Messages()

        self.beta = Beta()


def test_an_unexpected_error_from_the_sdk_becomes_a_provider_error(monkeypatch):
    client = FakeClient(TypeError("create() got an unexpected keyword argument 'fallbacks'"))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    provider = AnthropicProvider()
    with pytest.raises(ProviderError, match="TypeError"):
        provider.answer(system="s", prompt="p", images=[], schema={"type": "object"})
    assert client.kwargs["output_config"]["format"]["type"] == "json_schema"


def test_a_client_that_cannot_be_made_becomes_a_provider_error(monkeypatch):
    def no_client():
        raise RuntimeError("no credentials")

    monkeypatch.setattr(anthropic, "Anthropic", no_client)
    with pytest.raises(ProviderError, match="no credentials"):
        AnthropicProvider()
