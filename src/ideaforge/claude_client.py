"""Thin wrapper around the OpenAI-compatible API (DeepInfra) for IdeaForge."""

from __future__ import annotations

import json
import logging
import os
import time

from openai import OpenAI, OpenAIError

from ideaforge.config import CLAUDE_MAX_TOKENS, CLAUDE_MODEL

logger = logging.getLogger(__name__)

_DEEPINFRA_BASE_URL = "https://api.deepinfra.com/v1/openai"


class ClaudeClient:
    """Wrapper for LLM API calls with structured JSON output."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._api_key = api_key or os.environ.get("DEEPINFRA_API_KEY", "")
        self._model = model or CLAUDE_MODEL
        self._client = OpenAI(api_key=self._api_key, base_url=_DEEPINFRA_BASE_URL)

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = CLAUDE_MAX_TOKENS,
    ) -> dict | list:
        """Send a prompt and parse the response as JSON.

        Args:
            system_prompt: System message setting the model's role/behavior.
            user_prompt: The user message with data and instructions.
            max_tokens: Max response tokens.

        Returns:
            Parsed JSON as dict or list.

        Raises:
            ValueError: If the response isn't valid JSON.
            openai.OpenAIError: On API failures.
        """
        max_retries = 3
        last_error = None

        for attempt in range(1, max_retries + 1):
            logger.debug(
                "Sending request to %s (max_tokens=%d, attempt %d/%d)",
                self._model, max_tokens, attempt, max_retries,
            )

            response = self._client.chat.completions.create(
                model=self._model,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )

            text = response.choices[0].message.content.strip()
            logger.debug("Response length: %d chars", len(text))

            # Handle markdown code blocks
            if text.startswith("```"):
                lines = text.split("\n")
                # Remove first line (```json or ```) and last line (```)
                text = "\n".join(lines[1:-1]).strip()
            elif not text.startswith(("{", "[")):
                # LLM may prefix JSON with prose -- extract the first JSON block
                import re
                match = re.search(r'[\{\[][\s\S]*[\}\]]', text)
                if match:
                    text = match.group(0)

            try:
                return json.loads(text)
            except json.JSONDecodeError as e:
                last_error = e
                logger.warning(
                    "Attempt %d/%d: LLM returned invalid JSON: %s (raw: %.200s)",
                    attempt, max_retries, e, text,
                )
                if attempt < max_retries:
                    time.sleep(1)

        logger.error("All %d attempts returned invalid JSON", max_retries)
        raise ValueError(f"LLM returned invalid JSON after {max_retries} attempts: {last_error}")
