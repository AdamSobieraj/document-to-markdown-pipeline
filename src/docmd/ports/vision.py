"""Outbound vision/LLM port (OpenAI-compatible chat endpoint).

Domain logic never talks to an LLM directly — it renders the page and asks
the :class:`VisionClient` for Markdown. Swapping the endpoint (LM Studio,
OpenAI, vLLM, …) is an adapter change plus config, nothing else.
"""

from abc import ABC, abstractmethod


class VisionClient(ABC):
    """Port for converting a rendered document page (JPEG, base64) to Markdown."""

    @abstractmethod
    def extract_markdown(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str,
        max_tokens: int,
    ) -> str | None:
        """Send one page image to the vision endpoint.

        Args:
            system_prompt: Domain-level instructions for the model.
            user_prompt: Per-request instruction text.
            image_b64: Base64-encoded JPEG of the page.
            max_tokens: Generation limit.

        Returns:
            Markdown text, or ``None`` if the endpoint failed or returned no content.
        """
