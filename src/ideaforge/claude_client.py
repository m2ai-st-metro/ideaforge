"""Thin wrapper around the Anthropic SDK for IdeaForge."""

from __future__ import annotations

import json
import logging
import os

import anthropic

from ideaforge.config import CLAUDE_MAX_TOKENS, CLAUDE_MODEL

logger = logging.getLogger(__name__)


class ClaudeClient:
    """Wrapper for Anthropic API calls with structured JSON output."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self._model = model or CLAUDE_MODEL
        self._client = anthropic.Anthropic(api_key=self._api_key)

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = CLAUDE_MAX_TOKENS,
    ) -> dict | list:
        """Send a prompt to Claude and parse the response as JSON.

        Args:
            system_prompt: System message setting Claude's role/behavior.
            user_prompt: The user message with data and instructions.
            max_tokens: Max response tokens.

        Returns:
            Parsed JSON as dict or list.

        Raises:
            ValueError: If Claude's response isn't valid JSON.
            anthropic.APIError: On API failures.
        """
        logger.debug("Sending request to %s (max_tokens=%d)", self._model, max_tokens)

        response = self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )

        text = response.content[0].text.strip()
        logger.debug("Response length: %d chars", len(text))

        # Handle markdown code blocks
        if text.startswith("```"):
            lines = text.split("\n")
            # Remove first line (```json or ```) and last line (```)
            text = "\n".join(lines[1:-1]).strip()

        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse Claude response as JSON: %s", e)
            logger.debug("Raw response: %s", text[:500])
            raise ValueError(f"Claude returned invalid JSON: {e}") from e
