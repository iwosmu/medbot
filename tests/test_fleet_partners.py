"""Exercise provider protocol contracts offline, without secret credentials."""

import base64
import io
import json
import wave

import pytest

from medbot import fleet_partners as partners


async def test_search_only_publishes_requested_domains_and_deduplicates(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    monkeypatch.setenv("TAVILY_ALLOWED_DOMAINS", "venue.example")

    async def fake(service, url, headers, request):
        assert "Lustgarten, Berlin (52.519, 13.399)" in request["query"]
        assert request["include_domains"] == ["venue.example"]
        assert request["include_answer"] is False
        if "time_range" in request:
            assert (
                request["time_range"] == "week" and "public notices" in request["query"]
            )
            return {
                "results": [
                    {
                        "title": "Event programme",
                        "url": "https://venue.example/events",
                        "content": "Concert announced for Saturday.",
                    }
                ]
            }
        assert "visitor site map" in request["query"]
        item = {
            "title": "Visitor floor plan",
            "url": "https://www.venue.example/map.pdf",
            "content": "The marked meeting point is gate A.",
        }
        return {
            "results": [
                item,
                item,
                dict(item, url="javascript:alert(1)"),
                dict(item, url="https://venue.example.spoof.org/"),
            ]
        }

    monkeypatch.setattr(partners, "_post_json", fake)
    result = await partners.search_venue("Lustgarten", public_pin=(52.519, 13.399))
    assert [s["id"] for s in result["sources"]] == ["S1", "S2"]
    assert result["sources"][0]["kind"] == "possible visitor map"
    assert result["sources"][1]["kind"] == "recent event or public notice"


@pytest.mark.parametrize("source,success", [("F1", True), ("S4", False)])
async def test_handoff_rejects_invented_sources(monkeypatch, source, success):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    async def fake(service, url, headers, request):
        assert url.endswith("gemini-4-hydrogen:generateContent")
        assert "tools" not in request
        parts = request["contents"][0]["parts"]
        assert parts[2]["inlineData"] == {
            "mimeType": "image/jpeg",
            "data": base64.b64encode(image).decode("ascii"),
        }
        instructions = request["systemInstruction"]["parts"][0]["text"]
        assert "visible posture" in instructions and "Do not identify anyone" in instructions
        return {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {"thought": True, "text": "internal"},
                            {
                                "text": json.dumps(
                                    {
                                        "summary": "A mannequin lies on the mat [F1]. The operator reported a sign [O1].",
                                        "unknowns": ["Confirm which entrance is open."],
                                        "source_ids": [source, "O1"],
                                    }
                                )
                            },
                        ]
                    },
                }
            ]
        }

    monkeypatch.setattr(partners, "_post_json", fake)
    image = b"\xff\xd8\xfftestjpeg\xff\xd9"
    call = partners.logistics_brief(
        "Training hall",
        ["Operator reported a visible sign."],
        [],
        image_jpeg=image,
    )
    if success:
        assert (await call)["source_ids"] == ["F1", "O1"]
    else:
        with pytest.raises(partners.PartnerError, match="evidence"):
            await call


class _SpeechSocket:
    def __init__(self, replies):
        self.sent = []
        self.replies = iter(replies)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def send(self, msg):
        self.sent.append(json.loads(msg))

    async def recv(self):
        return json.dumps(next(self.replies))


async def test_gradium_transcribes_byte_frames_and_separates_partial_events(
    monkeypatch,
):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    socket = _SpeechSocket(
        [
            {"type": "ready"},
            {"type": "step"},
            {"type": "text", "text": "East"},
            {"type": "end_text"},
            {"type": "text", "text": "gate"},
            {"type": "end_of_stream"},
        ]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: socket)
    pcm = bytes(3890)
    assert await partners.transcribe_drill(pcm) == "East gate"
    assert [s["type"] for s in socket.sent] == [
        "setup",
        "audio",
        "audio",
        "end_of_stream",
    ]
    assert (
        b"".join(
            base64.b64decode(s["audio"]) for s in socket.sent if s["type"] == "audio"
        )
        == pcm
    )
    with pytest.raises(partners.PartnerError):
        await partners.transcribe_drill(b"a" * (partners.MAX_PCM_BYTES + 2))


async def test_gradium_wav_uses_returned_audio_and_hides_provider_error(monkeypatch):
    monkeypatch.setenv("GRADIUM_API_KEY", "test-key")
    pcm = bytes(range(80))
    socket = _SpeechSocket(
        [
            {"type": "ready"},
            {"type": "audio", "audio": base64.b64encode(pcm).decode()},
            {"type": "end_of_stream"},
        ]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: socket)
    data = await partners.speak_drill("West gate")
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getframerate() == 48000
        assert wav.readframes(40) == pcm
    bad = _SpeechSocket(
        [{"type": "ready"}, {"type": "error", "message": "secret request details"}]
    )
    monkeypatch.setattr(partners, "connect", lambda *args, **kwargs: bad)
    with pytest.raises(partners.PartnerError) as error:
        await partners.speak_drill("West gate")
    assert error.value.status_code == 502 and "secret" not in str(error.value)


async def test_unconfigured_provider_fails_without_external_request(monkeypatch):
    monkeypatch.delenv("GRADIUM_API_KEY", raising=False)
    with pytest.raises(partners.PartnerError) as error:
        await partners.transcribe_drill(bytes(200))
    assert error.value.status_code == 503
