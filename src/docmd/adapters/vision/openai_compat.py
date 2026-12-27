"""OpenAI-compatible vision adapter (LM Studio, OpenAI, vLLM, …).

The only place in the codebase that imports the ``openai`` SDK. Endpoint
settings are injected from :mod:`docmd.config`; transport failures are
swallowed per page (returns ``None``) so a single flaky page does not kill
the whole run — matching the previous parser behavior.
"""

import structlog

from docmd.config import LlmSettings
from docmd.domain.errors import ConfigurationError
from docmd.ports.vision import VisionClient

logger = structlog.get_logger(__name__)


class OpenAICompatVisionClient(VisionClient):
    """Talks to any OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(
        self,
        settings: LlmSettings,
        *,
        temperature: float = 0.0,
        top_p: float = 0.1,
        stop: list[str] | None = None,
    ) -> None:
        from openai import OpenAI

        if not settings.base_url or not settings.model:
            raise ConfigurationError("Vision endpoint not configured (set LLM_BASE_URL and LLM_MODEL)")
        api_key = settings.api_key or "EMPTY"  # SDK requires a non-empty key
        self._model = settings.model
        self._temperature = temperature
        self._top_p = top_p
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

    def extract_markdown(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str,
        max_tokens: int,
    ) -> str | None:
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
        except Exception as exc:  # noqa: BLE001 - per-page failure must not kill the run
            logger.error("Vision endpoint call failed", model=self._model, error=str(exc))
            return None

        content = response.choices[0].message.content
        if not content:
            logger.warning("Vision endpoint returned empty content")
            return None
        return content
