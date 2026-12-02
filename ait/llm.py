"""Minimal, dependency-free LLM client.

Provider is chosen with environment variables, so the same code works with
Anthropic or any OpenAI-compatible endpoint (OpenAI, Azure OpenAI, Ollama, ...):

    AIT_PROVIDER=anthropic   ANTHROPIC_API_KEY=...   AIT_MODEL=claude-sonnet-5-5
    AIT_PROVIDER=openai      OPENAI_API_KEY=...      AIT_MODEL=gpt-4o-mini
                             OPENAI_BASE_URL=http://localhost:11434/v1   (optional, e.g. Ollama)

When no key is configured, `get_llm()` returns None and every feature falls
back to deterministic rules, so CI never breaks because an API key is missing.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Protocol


class LLM(Protocol):
    def complete(self, system: str, prompt: str) -> str: ...


class AnthropicLLM:
    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    def complete(self, system: str, prompt: str) -> str:
        body = {
            "model": self.model,
            "max_tokens": 2000,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps(body).encode(),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=60) as res:
            data = json.load(res)
        return "".join(block.get("text", "") for block in data.get("content", []))


class OpenAICompatibleLLM:
    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1"):
        self.api_key, self.model, self.base_url = api_key, model, base_url.rstrip("/")

    def complete(self, system: str, prompt: str) -> str:
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=60) as res:
            data = json.load(res)
        return data["choices"][0]["message"]["content"]


def get_llm() -> LLM | None:
    provider = os.getenv("AIT_PROVIDER", "").lower()
    if provider == "anthropic" and os.getenv("ANTHROPIC_API_KEY"):
        return AnthropicLLM(os.environ["ANTHROPIC_API_KEY"], os.getenv("AIT_MODEL", "claude-sonnet-5-5"))
    if provider == "openai" and os.getenv("OPENAI_API_KEY"):
        return OpenAICompatibleLLM(
            os.environ["OPENAI_API_KEY"],
            os.getenv("AIT_MODEL", "gpt-4o-mini"),
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        )
    return None


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of an LLM reply (models sometimes wrap it in prose or ```)."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(match.group(0))
