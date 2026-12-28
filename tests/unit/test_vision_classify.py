"""Tests for the OpenAI-compat vision adapter: error classification + retry wiring.

The adapter is exercised with a lightweight fake in place of the ``openai``
client, so no network (or SDK transport) is required. Retry mechanics themselves
are covered in ``test_retry.py``; here we assert the *adapter* classifies errors
correctly and degrades to ``None`` (a failed page must never kill the run).
"""

from docmd.adapters.vision.openai_compat import OpenAICompatVisionClient, classify_llm_error
from docmd.config import LlmSettings
from docmd.domain.errors import PermanentError, TransientError
from docmd.shared.retry import RetrySettings


class _StatusError(Exception):
    """Mimics an OpenAI-SDK status error (carries ``status_code``)."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code


# --- classify_llm_error (pure) ---------------------------------------------


def test_classify_4xx_is_permanent():
    for status in (400, 401, 403, 404, 413, 415, 422):
        assert isinstance(classify_llm_error(_StatusError(status)), PermanentError)


def test_classify_429_is_transient():
    assert isinstance(classify_llm_error(_StatusError(429)), TransientError)


def test_classify_5xx_is_transient():
    for status in (500, 502, 503, 504):
        assert isinstance(classify_llm_error(_StatusError(status)), TransientError)


def test_classify_no_status_is_transient():
    assert isinstance(classify_llm_error(ConnectionError("connection down")), TransientError)


# --- extract_markdown retry wiring (adapter) ---------------------------------


class _FakeMessage:
    def __init__(self, content: str) -> None:
        self.content = content


class _FakeChoice:
    def __init__(self, content: str) -> None:
        self.message = _FakeMessage(content)


class _FakeResponse:
    def __init__(self, content: str) -> None:
        self.choices = [_FakeChoice(content)]


class _FakeCompletions:
    def __init__(self, outcomes: list[object]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def create(self, **_: object) -> _FakeResponse:
        self.calls += 1
        outcome = self._outcomes[0] if self._outcomes else ""
        self._outcomes = self._outcomes[1:]
        if isinstance(outcome, BaseException):
            raise outcome
        return _FakeResponse(str(outcome))


class _FakeChat:
    def __init__(self, completions: _FakeCompletions) -> None:
        self.completions = completions


class _FakeClient:
    def __init__(self, outcomes: list[object]) -> None:
        self._completions = _FakeCompletions(outcomes)

    @property
    def chat(self) -> _FakeChat:
        return _FakeChat(self._completions)


def _make_client(outcomes: list[object]) -> tuple[OpenAICompatVisionClient, _FakeCompletions]:
    settings = LlmSettings(base_url="http://llm.test/v1", model="test-model", timeout_seconds=5.0)
    # base/max delay = 0 so the test does not actually sleep.
    retry = RetrySettings(max_attempts=3, base_delay_seconds=0.0, max_delay_seconds=0.0, jitter=False)
    client = OpenAICompatVisionClient(settings, retry=retry)
    fake = _FakeClient(outcomes)
    client._client = fake
    return client, fake._completions


def test_vision_retries_transient_then_succeeds() -> None:
    client, fake = _make_client([_StatusError(500), "HELLO"])
    out = client.extract_markdown(system_prompt="s", user_prompt="u", image_b64="aGVsbG8=", max_tokens=10)
    assert out == "HELLO"
    assert fake.calls == 2


def test_vision_fails_fast_on_4xx() -> None:
    client, fake = _make_client([_StatusError(400)])
    out = client.extract_markdown(system_prompt="s", user_prompt="u", image_b64="x", max_tokens=10)
    assert out is None
    assert fake.calls == 1  # a 4xx is not retried


def test_vision_exhausts_attempts_then_none() -> None:
    client, fake = _make_client([_StatusError(500), _StatusError(500), _StatusError(500)])
    out = client.extract_markdown(system_prompt="s", user_prompt="u", image_b64="x", max_tokens=10)
    assert out is None
    assert fake.calls == 3


def test_vision_empty_content_is_retried_then_none() -> None:
    # An empty 200 body is treated as a retryable transient (a sporadic LLM
    # hiccup), not a final result — so it is retried like any TransientError
    # and only degrades to None once the attempts are exhausted.
    client, fake = _make_client(["", "", ""])
    out = client.extract_markdown(system_prompt="s", user_prompt="u", image_b64="x", max_tokens=10)
    assert out is None
    assert fake.calls == 3  # retried like any transient, then degrades to None


def test_vision_empty_content_succeeds_after_retry() -> None:
    # The common failure mode: the first attempt comes back empty, a retry recovers.
    client, fake = _make_client(["", "HELLO"])
    out = client.extract_markdown(system_prompt="s", user_prompt="u", image_b64="x", max_tokens=10)
    assert out == "HELLO"
    assert fake.calls == 2
