"""vLLM (Qwen3-VL 8B) client for generating persona turns.

Talks to the localhost-only OpenAI-compatible endpoint stood up in Phase 3.

Thinking mode is disabled on every request: Qwen 3 defaults to emitting a
<think>...</think> block, and with a small max_tokens the whole budget gets
spent reasoning and the turn never reaches an actual answer
(finish_reason="length", empty user-visible text).
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8001/v1"
# MUST match `--served-model-name` in the box's vllm-qwen3.service unit: vLLM rejects
# a request whose `model` field names something it is not serving, so a mismatch here
# is a 404 on every turn rather than a degraded run. Changed with the vision swap
# (2026-08-19) from the text-only "qwen3-8b" to Qwen3-VL, which is what makes a persona
# able to SEE the photo it is sending rather than being told about it.
DEFAULT_MODEL = "qwen3-vl-8b"
API_KEY_FILE = Path.home() / ".vllm_api_key"


class VLLMError(RuntimeError):
    pass


def _read_api_key(path: Path = API_KEY_FILE) -> str:
    if not path.exists():
        raise VLLMError(f"vLLM API key file not found: {path}")
    raw = path.read_text().strip()
    # File is in systemd EnvironmentFile format: VLLM_API_KEY=<key>
    return raw.split("=", 1)[1].strip() if "=" in raw else raw


class VLLMClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        timeout: float = 120.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key or _read_api_key()
        self.timeout = timeout

    async def generate(
        self,
        messages: list[dict],
        max_tokens: int = 200,
        temperature: float = 0.8,
    ) -> str:
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            # REST field, top level. (`extra_body` is an OpenAI *client library*
            # wrapper key and is not understood by the raw HTTP API.)
            "chat_template_kwargs": {"enable_thinking": False},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            r = await client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                content=json.dumps(body),
            )
        if r.status_code != 200:
            raise VLLMError(f"vLLM returned HTTP {r.status_code}: {r.text[:400]}")

        data = r.json()
        try:
            choice = data["choices"][0]
            text = (choice["message"].get("content") or "").strip()
        except (KeyError, IndexError) as e:
            raise VLLMError(f"unexpected vLLM response shape: {data}") from e

        if not text:
            raise VLLMError(
                f"vLLM returned empty content (finish_reason="
                f"{choice.get('finish_reason')!r}). If finish_reason is 'length', "
                "thinking mode may have consumed the token budget."
            )
        return text

    async def health(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(f"{self.base_url.rsplit('/v1', 1)[0]}/health")
            return r.status_code == 200
        except Exception:
            return False
