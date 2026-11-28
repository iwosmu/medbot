"""The Gemini provider, with a fake client in place of google.genai.Client. Tests only.

Nothing here calls Google. The answers and errors the fake gives are built
with the installed SDK's own classes, so a change in the SDK shows up here.
"""

import importlib.util
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from assess import cli, report
from assess.assess import answer_schema, assess
from assess.providers import get
from assess.providers.base import ProviderError
from assess.schema import Transcript
from conftest import CannedProvider
from test_assess import answer
from test_report_cli import EveryFramePerson

genai = pytest.importorskip("google.genai")

import httpx  # noqa: E402
from google.auth import exceptions as auth_errors  # noqa: E402
from google.genai import errors, types  # noqa: E402

from assess.providers import gemini  # noqa: E402
from assess.providers.gemini import GeminiProvider  # noqa: E402

KEY = "not-a-real-key"  # a placeholder; the tests never call Google
ALL_ENV = (gemini.KEY_ENV, gemini.VERTEX_SWITCH, gemini.VERTEX_PROJECT, gemini.VERTEX_LOCATION, "GOOGLE_API_KEY")


def response(text: str | None = None, *, finish: str | None = "STOP", block: str | None = None):
    data: dict = {"usage_metadata": {"prompt_token_count": 900, "candidates_token_count": 200, "thoughts_token_count": 50}, "model_version": "fake-1"}
    if block:
        data["prompt_feedback"] = {"block_reason": block, "block_reason_message": "blocked by a filter"}
    else:
        candidate: dict = {"finish_reason": finish}
        if text is not None:
            candidate["content"] = {"role": "model", "parts": [{"text": "thinking about it", "thought": True}, {"text": text}]}
        data["candidates"] = [candidate]
    return types.GenerateContentResponse.model_validate(data)


class FakeClient:
    """Stands in for genai.Client: it records how it was made and called, then answers or raises."""

    def __init__(self, result=None, models=None):
        self.result = result
        self.listed = models
        self.made_with: dict = {}
        self.calls: list[dict] = []
        outer = self

        class Models:
            def generate_content(self, **kwargs):
                outer.calls.append(kwargs)
                result = outer.result.pop(0) if isinstance(outer.result, list) else outer.result
                if isinstance(result, BaseException):
                    raise result
                return result

            def list(self, **kwargs):
                if isinstance(outer.listed, BaseException):
                    raise outer.listed
                return iter(outer.listed)

        self.models = Models()

    def __call__(self, **kwargs):  # used as genai.Client(...)
        self.made_with = kwargs
        return self


@pytest.fixture
def env(monkeypatch):
    """A clean environment with an API key. Tests change it from there."""
    for name in ALL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(gemini.KEY_ENV, KEY)
    return monkeypatch


def provider_with(monkeypatch, result=None, **options) -> tuple[GeminiProvider, FakeClient]:
    client = FakeClient(result)
    monkeypatch.setattr(genai, "Client", client)
    return GeminiProvider(**options), client


def ask(provider, images=None):
    return provider.answer(system="the rules", prompt="the question", images=images or [], schema=answer_schema(["img1", "img2"]))


# --- credentials


def test_no_credential_says_which_variables_to_set_and_makes_no_client(env):
    env.delenv(gemini.KEY_ENV)
    client = FakeClient()
    env.setattr(genai, "Client", client)
    with pytest.raises(ProviderError) as e:
        GeminiProvider()
    for name in (gemini.KEY_ENV, gemini.VERTEX_SWITCH, gemini.VERTEX_PROJECT, gemini.VERTEX_LOCATION):
        assert name in str(e.value)
    assert client.made_with == {}


def test_an_api_key_makes_a_developer_api_client_with_the_timeout_in_ms_and_no_retry(env):
    env.setenv("GOOGLE_API_KEY", "another-key")  # the SDK would prefer this one; the provider must not let it
    provider, client = provider_with(env, timeout_s=12.5)
    assert client.made_with["api_key"] == KEY and client.made_with["vertexai"] is False
    assert "project" not in client.made_with
    options = client.made_with["http_options"]
    assert options.timeout == 12500 and options.retry_options.attempts == 1
    assert provider.provider == "gemini" and provider.model == "gemini-4-neon" and provider.licence is None


def test_the_vertex_switch_wins_over_a_key_and_uses_project_and_location(env):
    env.setenv(gemini.VERTEX_SWITCH, "true")
    env.setenv(gemini.VERTEX_PROJECT, "a-project")
    env.setenv(gemini.VERTEX_LOCATION, "europe-west4")
    _, client = provider_with(env)
    assert client.made_with["vertexai"] is True and "api_key" not in client.made_with
    assert client.made_with["project"] == "a-project" and client.made_with["location"] == "europe-west4"


def test_vertex_without_a_location_names_the_missing_variable(env):
    env.delenv(gemini.KEY_ENV)
    env.setenv(gemini.VERTEX_SWITCH, "1")
    env.setenv(gemini.VERTEX_PROJECT, "a-project")
    with pytest.raises(ProviderError, match=f"{gemini.VERTEX_LOCATION} is not set"):
        GeminiProvider()


def test_vertex_without_application_default_credentials_is_a_clear_error_at_either_step(env):
    env.setenv(gemini.VERTEX_SWITCH, "true")
    env.setenv(gemini.VERTEX_PROJECT, "a-project")
    env.setenv(gemini.VERTEX_LOCATION, "global")
    missing = auth_errors.DefaultCredentialsError("Your default credentials were not found.")

    def no_client(**kwargs):
        raise missing

    env.setattr(genai, "Client", no_client)
    with pytest.raises(ProviderError, match="gcloud auth application-default login"):
        GeminiProvider()
    provider, _ = provider_with(env, missing)  # the SDK looks for them only at the first request
    with pytest.raises(ProviderError, match="gcloud auth application-default login"):
        ask(provider)


def test_credential_mode_reads_the_environment_it_is_given():
    assert gemini.credential_mode({}) is None
    assert gemini.credential_mode({gemini.KEY_ENV: "  "}) is None
    assert gemini.credential_mode({gemini.KEY_ENV: "k"}) == "api_key"
    assert gemini.credential_mode({gemini.KEY_ENV: "k", gemini.VERTEX_SWITCH: "True"}) == "vertex"
    assert gemini.credential_mode({gemini.VERTEX_SWITCH: "false", gemini.VERTEX_PROJECT: "p"}) is None


# --- the request and a good answer


def test_the_request_holds_the_same_pictures_prompt_and_schema_as_the_other_providers(env, evidence):
    provider, client = provider_with(env, response(json.dumps(answer())), model="some-model")
    result = assess(evidence, Transcript(text="He is quiet."), provider)
    assert result.error is None and result.position.value == "lying" and result.position.images == ["img1", "img2"]
    assert result.model.provider == "gemini" and result.model.name == "some-model" and result.elapsed_s is not None

    call = client.calls[0]
    assert call["model"] == "some-model"
    config = call["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == answer_schema(["img1", "img2"])
    assert config.response_schema is None and config.temperature is None
    assert "cannot_tell" in config.system_instruction and config.max_output_tokens == gemini.MAX_OUTPUT_TOKENS
    parts = call["contents"]
    assert [p.text is not None for p in parts] == [True, False, True, False, True]  # label, picture, label, picture, prompt
    assert parts[0].text.startswith("img1, whole frame") and "He is quiet." in parts[-1].text
    picture = parts[1].inline_data
    assert picture.mime_type == "image/jpeg" and Image.open(io.BytesIO(picture.data)).size == evidence[0].image.size
    assert provider.last_stats["prompt_tokens"] == 900 and provider.last_stats["thought_tokens"] == 50
    assert provider.last_stats["model_version"] == "fake-1" and provider.last_stats["request_s"] >= 0


def test_thoughts_are_not_part_of_the_answer(env):
    provider, _ = provider_with(env, response('{"a": 1}'))
    assert ask(provider) == '{"a": 1}'


# --- errors: each one is a ProviderError with a clear text, so no assessment is written


def api_error(code: int, status: str, message: str):
    cls = errors.ClientError if code < 500 else errors.ServerError
    return cls(code, {"error": {"code": code, "status": status, "message": message}})


@pytest.mark.parametrize(("code", "status"), [(404, "NOT_FOUND"), (503, "UNAVAILABLE")])
def test_default_falls_back_once_and_records_working_model(env, evidence, code, status):
    ok = response(json.dumps(answer()))
    provider, client = provider_with(env, [api_error(code, status, "model unavailable"), ok, ok])
    report = assess(evidence, None, provider)
    assert report.model.name == provider.model == gemini.FALLBACK_MODEL
    assert ask(provider)
    assert [c["model"] for c in client.calls] == [gemini.DEFAULT_MODEL, gemini.FALLBACK_MODEL, gemini.FALLBACK_MODEL]
    assert client.calls[0]["contents"] == client.calls[1]["contents"]
    assert 0 < client.calls[1]["config"].http_options.timeout <= provider.timeout_s * 1000


@pytest.mark.parametrize("model", [gemini.DEFAULT_MODEL, gemini.FALLBACK_MODEL, "pinned-choice"])
def test_explicit_model_preserves_the_operator_choice(env, model):
    provider, client = provider_with(env, api_error(404, "NOT_FOUND", "missing"), model=model)
    with pytest.raises(ProviderError):
        ask(provider)
    assert [c["model"] for c in client.calls] == [model]


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (api_error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota."), "quota or rate limit reached (429 RESOURCE_EXHAUSTED): You exceeded"),
        (api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), "answered 400 INVALID_ARGUMENT: API key not valid"),
        (api_error(403, "PERMISSION_DENIED", "Your API key was reported as leaked."), "did not accept the credential (403 PERMISSION_DENIED)"),
        (api_error(404, "NOT_FOUND", "models/x is not found"), "assess models --provider gemini"),
        (api_error(503, "UNAVAILABLE", "The model is overloaded."), "failed on Google's side (503 UNAVAILABLE)"),
        (api_error(504, "DEADLINE_EXCEEDED", "Deadline expired."), "did not answer in time"),
        (httpx.ReadTimeout("timed out"), "no answer from the Gemini API within 60 s (ReadTimeout)"),
        (httpx.ConnectError("[Errno 8] nodename nor servname provided"), "no connection to the Gemini API (ConnectError)"),
        (auth_errors.TransportError("could not reach oauth2.googleapis.com"), "no connection to the Gemini API"),
        (auth_errors.RefreshError("invalid_grant"), "could not be refreshed"),
        (TypeError("generate_content() got an unexpected keyword argument 'config'"), "TypeError"),
    ],
)
def test_an_error_from_the_api_the_network_or_the_sdk_becomes_a_clear_provider_error(env, error, says):
    provider, client = provider_with(env, error)
    with pytest.raises(ProviderError) as e:
        ask(provider)
    assert len(client.calls) == (2 if getattr(error, "code", None) in (404, 503) else 1)
    assert provider.model == gemini.DEFAULT_MODEL
    assert says in str(e.value)
    assert provider.last_stats == {}


@pytest.mark.parametrize(
    ("answer_", "says"),
    [
        (response(block="SAFETY"), "blocked the request (SAFETY: blocked by a filter)"),
        (response(block="PROHIBITED_CONTENT"), "blocked the request (PROHIBITED_CONTENT"),
        (response("{", finish="SAFETY"), "blocked its own answer (finish reason SAFETY)"),
        (response('{"seen": [', finish="MAX_TOKENS"), "cut off"),
        (response("{}", finish="MALFORMED_RESPONSE"), "finish reason MALFORMED_RESPONSE"),
        (response(None), "empty answer (no text)"),
        (response("  \n"), "empty answer (no text)"),
        (types.GenerateContentResponse(), "empty answer (no candidate)"),
    ],
)
def test_a_blocked_cut_off_or_empty_answer_is_a_provider_error_not_a_finding(env, evidence, answer_, says):
    provider, _ = provider_with(env, answer_)
    with pytest.raises(ProviderError) as e:
        assess(evidence, None, provider)
    assert says in str(e.value)


def test_the_key_never_shows_in_an_error_text(env):
    provider, _ = provider_with(env, api_error(400, "INVALID_ARGUMENT", f"API key {KEY} is not valid"))
    with pytest.raises(ProviderError) as e:
        ask(provider)
    assert KEY not in str(e.value) and "[key removed]" in str(e.value)
    assert e.value.__cause__ is None  # the SDK's own error is not chained into a later traceback

    def no_client(**kwargs):
        raise ValueError(f"bad key {kwargs['api_key']}")

    env.setattr(genai, "Client", no_client)
    with pytest.raises(ProviderError) as e:
        GeminiProvider()
    assert KEY not in str(e.value)


def test_a_timeout_that_is_not_positive_is_refused_and_a_tiny_one_is_not_turned_off(env):
    with pytest.raises(ProviderError, match="more than 0"):
        provider_with(env, timeout_s=0)
    _, client = provider_with(env, timeout_s=0.0001)
    assert client.made_with["http_options"].timeout == 1  # 0 would mean "no timeout" to the SDK


def test_an_answer_that_does_not_fit_the_schema_gives_no_findings(env, evidence):
    provider, _ = provider_with(env, response("I am sorry, I cannot look at this."))
    result = assess(evidence, None, provider)
    assert "could not be used" in result.error
    assert all(getattr(result, name).value == "cannot_tell" for name in ("conscious", "position", "trapped"))

    wrong, _ = provider_with(env, response(json.dumps({"position": {"value": "flying", "images": ["img9"]}})))
    result = assess(evidence, None, wrong)
    assert result.position.value == "cannot_tell" and any("not allowed" in note for note in result.notes)


# --- the command line


def found(video, tmp_path) -> Path:
    out = tmp_path / "r"
    report.find(str(video), out, EveryFramePerson(), every_s=0.5)
    return out


def test_cli_with_no_credential_exits_4_writes_the_note_and_keeps_the_earlier_assessment(env, video, tmp_path, capsys):
    env.delenv(gemini.KEY_ENV)
    out = found(video, tmp_path)
    assert cli.main(["reassess", str(out), "--provider", "gemini"]) == cli.EXIT_NOT_ASSESSED
    saved = report.read(out)
    assert saved["assessment"] is None and gemini.KEY_ENV in saved["assessment_note"] and gemini.VERTEX_PROJECT in saved["assessment_note"]

    report.add_assessment(out, saved, CannedProvider(json.dumps(answer())), None)
    assert cli.main(["reassess", str(out), "--provider", "gemini"]) == cli.EXIT_NOT_ASSESSED
    saved = report.read(out)
    assert saved["assessment"]["position"]["value"] == "lying" and "earlier assessment was kept" in saved["assessment_note"]


@pytest.mark.parametrize(
    "result",
    [api_error(429, "RESOURCE_EXHAUSTED", "quota"), httpx.ReadTimeout("timed out"), response(block="SAFETY"), response("not json at all")],
)
def test_a_failed_gemini_reassess_keeps_the_earlier_assessment(env, video, tmp_path, capsys, result):
    out = found(video, tmp_path)
    report.add_assessment(out, report.read(out), CannedProvider(json.dumps(answer())), Transcript(text="first"))
    env.setattr(genai, "Client", FakeClient(result))
    assert cli.main(["reassess", str(out), "--provider", "gemini"]) == cli.EXIT_NOT_ASSESSED
    saved = report.read(out)
    assert saved["assessment"]["position"]["value"] == "lying" and saved["assessment"]["model"]["provider"] == "test"
    assert saved["transcript"]["text"] == "first" and "earlier assessment was kept" in saved["assessment_note"]
    assert KEY not in json.dumps(saved) and KEY not in "".join(capsys.readouterr())


def test_an_unusable_answer_with_no_earlier_assessment_is_written_with_its_error(env, video, tmp_path, capsys):
    out = found(video, tmp_path)
    env.setattr(genai, "Client", FakeClient(response("not json at all")))
    assert cli.main(["reassess", str(out), "--provider", "gemini"]) == 0
    saved = report.read(out)
    assert "could not be used" in saved["assessment"]["error"] and saved["assessment"]["position"]["value"] == "cannot_tell"


def test_cli_reassess_with_gemini_prints_the_findings_and_the_time_and_passes_the_timeout(env, video, tmp_path, capsys):
    out = found(video, tmp_path)
    client = FakeClient(response(json.dumps(answer())))
    env.setattr(genai, "Client", client)
    assert cli.main(["reassess", str(out), "--provider", "gemini", "--model", "m-2", "--timeout", "20"]) == 0
    printed = capsys.readouterr().out
    assert "assessment by gemini:m-2 in " in printed and "lying (high)" in printed and "request_s=" in printed
    assert client.made_with["http_options"].timeout == 20000 and client.calls[0]["model"] == "m-2"
    assert report.read(out)["assessment"]["model"] == {"provider": "gemini", "name": "m-2", "licence": None}


def test_cli_timeout_is_refused_for_a_provider_without_one(env, video, tmp_path, capsys):
    out = found(video, tmp_path)
    assert cli.main(["reassess", str(out), "--provider", "mlx", "--timeout", "5"]) == cli.EXIT_USAGE
    with pytest.raises(ProviderError, match="no timeout"):
        get("mlx", timeout=5)


def test_cli_models_lists_what_the_api_returns_and_checks_the_default(env, capsys):
    listed = [
        types.Model(name=f"models/{gemini.DEFAULT_MODEL}", display_name="The default", supported_actions=["generateContent", "countTokens"]),
        types.Model(name="publishers/google/models/other", display_name="Other"),  # Vertex: no actions given
    ]
    env.setattr(genai, "Client", FakeClient(models=listed))
    assert cli.main(["models", "--provider", "gemini"]) == 0
    printed = capsys.readouterr().out
    assert f"models/{gemini.DEFAULT_MODEL}" in printed and "generateContent, countTokens" in printed
    assert "publishers/google/models/other" in printed and "actions not said" in printed
    assert "2 models" in printed and "is in this list" in printed

    env.setattr(genai, "Client", FakeClient(models=listed[1:]))
    assert cli.main(["models", "--provider", "gemini"]) == 0
    assert "is NOT in this list" in capsys.readouterr().out


def test_cli_models_without_a_credential_or_with_an_api_error_exits_4_with_the_reason(env, capsys):
    env.setattr(genai, "Client", FakeClient(models=api_error(403, "PERMISSION_DENIED", f"key {KEY} blocked")))
    assert cli.main(["models", "--provider", "gemini"]) == cli.EXIT_NOT_ASSESSED
    printed = capsys.readouterr().err
    assert "could not list the models" in printed and "PERMISSION_DENIED" in printed and KEY not in printed
    env.delenv(gemini.KEY_ENV)
    assert cli.main(["models", "--provider", "gemini"]) == cli.EXIT_NOT_ASSESSED
    assert gemini.KEY_ENV in capsys.readouterr().err


# --- the comparison script


def test_the_comparison_adds_gemini_only_when_a_credential_is_set():
    path = Path(__file__).parents[1] / "scripts" / "compare-models.py"
    spec = importlib.util.spec_from_file_location("compare_models", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.default_names({}) == module.LOCAL
    assert module.default_names({gemini.KEY_ENV: "k"}) == [*module.LOCAL, f"gemini:{gemini.DEFAULT_MODEL}"]
    assert module.default_names({gemini.VERTEX_SWITCH: "true"})[-1].startswith("gemini:")
