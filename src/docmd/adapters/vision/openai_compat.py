"""OpenAI-compatible vision adapter (LM Studio, OpenAI, vLLM, …).

The only place in the codebase that imports the ``openai`` SDK. Endpoint
settings are injected from :mod:`docmd.config`; transport failures are
swallowed per page (returns ``None``) so a single flaky page does not kill
the whole run — matching the previous parser behavior.
"""

import structlog

from docmd.config import LlmSettings
from docmd.domain.errors import ConfigurationError, PermanentError, PipelineError, TransientError
from docmd.ports.vision import VisionClient
from docmd.shared.retry import RetrySettings, call_with_retry

logger = structlog.get_logger(__name__)


def classify_llm_error(exc: BaseException) -> PipelineError:
    """Translate an OpenAI-SDK (or generic) exception into a domain error.

    The SDK marks HTTP status errors with a ``status_code`` attribute. 4xx
    client errors are non-retryable (:class:`PermanentError`) — a request the
    server rejected will not succeed on retry — while timeouts, connection
    errors, 429 rate limits and 5xx server errors are retryable
    (:class:`TransientError`).
    """
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return PermanentError(f"Vision endpoint rejected the request: HTTP {status}")
    return TransientError(f"Vision endpoint call failed: {exc}")


class OpenAICompatVisionClient(VisionClient):
    """Talks to any OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(
        self,
        settings: LlmSettings,
        *,
        temperature: float = 0.0,
        top_p: float = 0.1,
        stop: list[str] | None = None,
        retry: RetrySettings | None = None,
    ) -> None:
        from openai import OpenAI

        if not settings.base_url or not settings.model:
            raise ConfigurationError("Vision endpoint not configured (set LLM_BASE_URL and LLM_MODEL)")
        api_key = settings.api_key or "EMPTY"  # SDK requires a non-empty key
        self._model = settings.model
        self._temperature = temperature
        self._top_p = top_p
        self._retry = retry if retry is not None else RetrySettings()
        # No stop tokens by default: the goal is to reproduce a whole page as
        # Markdown, and pages (e.g. ISO 20022 specs) legitimately contain ```
        # code fences, so a fence stop-sequence would truncate the output.
        # (An empty-string stop sequence is also rejected by some servers —
        # LM Studio returns a 400 for it.) Callers may opt in with a list.
        self._stop = stop
        logger.info(
            "OpenAICompatVisionClient initialized",
            base_url=settings.base_url,
            model=settings.model,
            headers=sorted(settings.default_headers) or None,
        )
        self._client = OpenAI(
            base_url=settings.base_url,
            api_key=api_key,
            timeout=settings.timeout_seconds,
            default_headers=settings.default_headers or None,
        )

    def _call_once(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str,
        max_tokens: int,
    ) -> str:
        """A single extraction attempt.

        Any SDK exception is translated into a domain error so the retry layer
        can decide whether it is retryable. A 200 response with empty content is
        treated as a *retryable transient*: a single page flaking to empty (a
        truncation, a ``max_tokens`` boundary, a swallowed mid-stream error) is
        far more common than a genuinely blank page, so it is raised as a
        :class:`TransientError` and retried like any other transient rather than
        accepted as a final "nothing to say" result.
        """
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                            },
                        ],
                    },
                ],
                temperature=self._temperature,
                max_tokens=max_tokens,
                top_p=self._top_p,
                stop=self._stop if self._stop else None,
            )
        except Exception as exc:  # noqa: BLE001 - translated to a domain error below
            raise classify_llm_error(exc) from exc

        content = response.choices[0].message.content
        if not content:
            raise TransientError("Vision endpoint returned empty content (retryable)")
        return content

    def _log_retry(self, attempt: int, exc: BaseException, delay: float) -> None:
        logger.warning(
            "Retrying vision extraction",
            attempt=attempt + 1,
            delay_seconds=round(delay, 3),
            error=str(exc),
        )

    def extract_markdown(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str,
        max_tokens: int,
    ) -> str | None:
        # Per-page failures must never kill the run (the port returns ``None``).
        # Transient errors are retried with backoff + jitter; non-retryable
        # errors (e.g. 4xx) fail fast. Either way we degrade to ``None`` here.
        try:
            content = call_with_retry(
                lambda: self._call_once(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    image_b64=image_b64,
                    max_tokens=max_tokens,
                ),
                settings=self._retry,
                retryable=lambda exc: isinstance(exc, TransientError),
                on_retry=self._log_retry,
            )
        except Exception as exc:  # noqa: BLE001 - a failed page must not kill the run
            logger.error("Vision endpoint call failed", model=self._model, error=str(exc))
            return None

        # ``_call_once`` either returns non-empty content or raises a
        # TransientError on an empty body, so ``content`` is guaranteed non-empty
        # here. An exhausted empty-body retry lands in the ``except`` above.
        return content
