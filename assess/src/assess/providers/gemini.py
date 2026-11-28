"""Gemini through Google's google-genai SDK. The provider the team chose for the assessment (#12).

Know what this does before you use it: the pictures of the person leave this
machine and go to Google, and it needs internet, which the robot's wifi does
not have. With no internet, use the local model (--provider mlx).

Two ways to authenticate, chosen from the environment:

- GEMINI_API_KEY: the Gemini Developer API.
- GOOGLE_GENAI_USE_VERTEXAI=true with GOOGLE_CLOUD_PROJECT and
  GOOGLE_CLOUD_LOCATION: Vertex AI, with application-default credentials.
  When this switch is on it wins over a key.

The call is client.models.generate_content with a JSON schema for the answer
(response_json_schema). Google's documentation calls this API "legacy, fully
supported" and recommends the Interactions API for new code. This provider
does not use it: it stores each request on Google's side by default, and its
error classes are not public in this SDK version. Every call here was checked
against google-genai 3.6.1 as installed and the documentation of 2026-11-28.

The Hydrogen and Flash benchmarks used the Gemini Developer API on
2026-11-28. The Vertex AI path has not run with real credentials. See
the README for what was seen.
"""

from __future__ import annotations

import io
import os
import time
from collections.abc import Mapping

from .base import LabelledImage, ProviderError

DEFAULT_MODEL = "gemini-4-neon"
FALLBACK_MODEL = "gemini-4-hydrogen"
DEFAULT_TIMEOUT_S = 60.0
# The model thinks before it answers and those tokens count too, so the limit is generous.
MAX_OUTPUT_TOKENS = 16384

KEY_ENV = "GEMINI_API_KEY"
VERTEX_SWITCH = "GOOGLE_GENAI_USE_VERTEXAI"
VERTEX_PROJECT = "GOOGLE_CLOUD_PROJECT"
VERTEX_LOCATION = "GOOGLE_CLOUD_LOCATION"
HOW_TO = (
    f"set {KEY_ENV} (Gemini Developer API), or {VERTEX_SWITCH}=true with {VERTEX_PROJECT} and "
    f"{VERTEX_LOCATION} (Vertex AI, application-default credentials)"
)

# Finish reasons that mean a filter stopped the answer. Names from types.FinishReason in the installed SDK.
BLOCKED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "MODEL_ARMOR"}


def credential_mode(env: Mapping[str, str] | None = None) -> str | None:
    """Which credential the environment names: "vertex", "api_key" or None. It tells nothing about the key itself."""
    env = os.environ if env is None else env
    if env.get(VERTEX_SWITCH, "").strip().lower() in ("true", "1"):
        return "vertex"
    if env.get(KEY_ENV, "").strip():
        return "api_key"
    return None


def _scrub(text: str, secret: str | None) -> str:
    """The text with the key taken out. Error texts go into reports and logs; a key must not."""
    return text.replace(secret, "[key removed]") if secret else text


def _name(value) -> str:
    return getattr(value, "name", None) or str(value)


def _is(error: BaseException, *names: str) -> bool:
    """Is the error one of these classes, by name? The SDK can sit on httpx or on httpx2: same names, different classes."""
    return any(cls.__name__ in names for cls in type(error).__mro__)


def _explain(error: BaseException, *, model: str, timeout_s: float, vertex: bool) -> str:
    """One clear sentence for an error from the SDK, the network or the credentials."""
    from google.auth import exceptions as auth_errors
    from google.genai import errors

    if isinstance(error, errors.APIError):
        code, status = error.code, error.status or ""
        said = (error.message or "").strip()[:300] or "no message"
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            return f"the Gemini API refused the request: quota or rate limit reached ({code} {status}): {said}"
        if code in (401, 403) or status in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
            return f"the Gemini API did not accept the credential ({code} {status}): {said}"
        if code == 404 or status == "NOT_FOUND":
            return f"no model {model!r} for this account ({code} {status}): list them with `assess models --provider gemini`"
        if code in (408, 504) or status == "DEADLINE_EXCEEDED":
            return f"the Gemini API did not answer in time ({code} {status}): {said}"
        if isinstance(code, int) and code >= 500:
            return f"the Gemini API failed on Google's side ({code} {status}): {said}"
        return f"the Gemini API answered {code} {status}: {said}"
    if _is(error, "TimeoutException"):
        return f"no answer from the Gemini API within {timeout_s:g} s ({type(error).__name__}); raise --timeout or check the link"
    if isinstance(error, auth_errors.DefaultCredentialsError):
        return "Vertex AI found no application-default credentials: run `gcloud auth application-default login`"
    if isinstance(error, auth_errors.RefreshError):
        return f"the Google credentials could not be refreshed: {str(error)[:300]}"
    if isinstance(error, auth_errors.TransportError) or _is(error, "TransportError"):
        return f"no connection to the Gemini API ({type(error).__name__}); the robot's wifi has no internet"
    where = "Vertex AI" if vertex else "Gemini"
    return f"the {where} call failed: {type(error).__name__}: {str(error)[:300]}"


def _client(timeout_s: float, env: Mapping[str, str] | None = None):
    """A client for the credential the environment names. Returns (client, is it Vertex, the key or None)."""
    try:
        from google import genai
        from google.genai import types
    except ImportError as e:
        raise ProviderError("the Gemini provider needs the google-genai package: run `uv sync --extra gemini`") from e
    if not timeout_s or timeout_s <= 0:
        raise ProviderError(f"the timeout must be more than 0 s, not {timeout_s}")
    env = os.environ if env is None else env
    mode = credential_mode(env)
    if mode is None:
        raise ProviderError(f"no Gemini credential: {HOW_TO}")
    # HttpOptions.timeout is in milliseconds, and 0 would mean "no timeout". One attempt: a retry would make the
    # wait longer than the timeout says. The timeout is for the HTTP request; a credential lookup is not in it.
    options = types.HttpOptions(timeout=max(1, round(timeout_s * 1000)), retry_options=types.HttpRetryOptions(attempts=1))
    key = None
    if mode == "vertex":
        missing = [name for name in (VERTEX_PROJECT, VERTEX_LOCATION) if not env.get(name, "").strip()]
        if missing:
            raise ProviderError(f"{VERTEX_SWITCH} is on but {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not set: {HOW_TO}")
    else:
        key = env[KEY_ENV].strip()
    try:
        # Mode and credential are passed in full, so the SDK does not pick another one from the environment.
        if mode == "vertex":
            client = genai.Client(vertexai=True, project=env[VERTEX_PROJECT].strip(), location=env[VERTEX_LOCATION].strip(), http_options=options)
        else:
            client = genai.Client(vertexai=False, api_key=key, http_options=options)
    except Exception as e:  # e.g. no application-default credentials
        why = _explain(e, model="", timeout_s=timeout_s, vertex=mode == "vertex")
        raise ProviderError(_scrub(f"no Gemini client: {why}", key)) from None
    return client, mode == "vertex", key


def list_models(*, timeout_s: float = DEFAULT_TIMEOUT_S, env: Mapping[str, str] | None = None) -> list[dict]:
    """The models this credential can use, asked from the live API. Nothing is filtered out."""
    client, vertex, key = _client(timeout_s, env)
    try:
        return [
            {
                "name": model.name or "",
                "display_name": model.display_name or "",
                "actions": list(model.supported_actions or []),  # Vertex may send none: that is "not said", not "cannot"
                "input_token_limit": model.input_token_limit,
            }
            for model in client.models.list()
        ]
    except Exception as e:
        why = _explain(e, model="", timeout_s=timeout_s, vertex=vertex)
        raise ProviderError(_scrub(f"could not list the models: {why}", key)) from None


def _jpeg(image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


class GeminiProvider:
    provider = "gemini"
    licence = None  # a hosted service, not a licensed model

    def __init__(self, model: str | None = None, *, timeout_s: float = DEFAULT_TIMEOUT_S, max_tokens: int = MAX_OUTPUT_TOKENS):
        self.model = model if model is not None else DEFAULT_MODEL
        self._allow_fallback = model is None
        self.timeout_s = timeout_s
        self.max_tokens = max_tokens
        self.last_stats: dict = {}
        self._client, self._vertex, self._key = _client(timeout_s)

    def answer(self, *, system: str, prompt: str, images: list[LabelledImage], schema: dict) -> str:
        from google.genai import errors, types

        # Each picture comes right after its label, so the model can tell which id it is looking at.
        parts = []
        for item in images:
            parts.append(types.Part.from_text(text=f"{item.label}:"))
            parts.append(types.Part.from_bytes(data=_jpeg(item.image), mime_type="image/jpeg"))
        parts.append(types.Part.from_text(text=prompt))
        self.last_stats = {}
        started = time.perf_counter()
        model = self.model
        try:
            # Gemini 4 ignores temperature. Keep the same schema and labelled images across attempts.
            config = types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=self.max_tokens,
            )
            try:
                response = self._client.models.generate_content(model=model, contents=parts, config=config)
            except errors.APIError as error:
                remaining_ms = int((self.timeout_s - (time.perf_counter() - started)) * 1000)
                unavailable = (error.code, error.status) in {
                    (404, "NOT_FOUND"), (404, None), (503, "UNAVAILABLE"), (503, None),
                }
                if not (self._allow_fallback and model == DEFAULT_MODEL and unavailable and remaining_ms > 0):
                    raise
                model = FALLBACK_MODEL
                config = config.model_copy(update={"http_options": types.HttpOptions(
                    timeout=remaining_ms, retry_options=types.HttpRetryOptions(attempts=1),
                )})
                response = self._client.models.generate_content(model=model, contents=parts, config=config)
        except Exception as e:  # the API, the network, the credentials, or an argument this SDK version does not take
            why = _explain(e, model=model, timeout_s=self.timeout_s, vertex=self._vertex)
            # `from None`: the SDK's own error can carry request details, and nothing of that should be printed later.
            raise ProviderError(_scrub(f"{why} (after {time.perf_counter() - started:.1f} s)", self._key)) from None
        request_s = round(time.perf_counter() - started, 2)
        usage = getattr(response, "usage_metadata", None)
        self.last_stats = {
            "request_s": request_s,
            "prompt_tokens": getattr(usage, "prompt_token_count", None),
            "answer_tokens": getattr(usage, "candidates_token_count", None),
            "thought_tokens": getattr(usage, "thoughts_token_count", None),
            "model_version": getattr(response, "model_version", None),
        }
        answer = self._text(response)
        # assess() reads provider.model after answer() when it writes the report.
        self.model = model
        return answer

    def _text(self, response) -> str:
        """The answer's text, or a ProviderError that says why there is none. No answer is never turned into findings."""
        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and feedback.block_reason:
            said = f": {feedback.block_reason_message}" if feedback.block_reason_message else ""
            raise ProviderError(_scrub(f"Gemini blocked the request ({_name(feedback.block_reason)}{said}); there is no answer", self._key))
        candidates = response.candidates or []
        if not candidates:
            raise ProviderError("Gemini sent an empty answer (no candidate)")
        reason = _name(candidates[0].finish_reason) if candidates[0].finish_reason else None
        if reason == "MAX_TOKENS":
            raise ProviderError(f"Gemini's answer was cut off at {self.max_tokens} tokens (MAX_TOKENS)")
        if reason in BLOCKED:
            raise ProviderError(f"Gemini blocked its own answer (finish reason {reason}); there is no answer")
        if reason not in (None, "STOP"):
            raise ProviderError(f"Gemini stopped without a usable answer (finish reason {reason})")
        text = response.text
        if not text or not text.strip():
            raise ProviderError("Gemini sent an empty answer (no text)")
        return text
