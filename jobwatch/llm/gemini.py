"""Minimal Gemini API client (REST generateContent, JSON-schema constrained output).

UNVERIFIED against the live API at the time of writing (no key was available): run
`jobwatch llm-test` once after adding GEMINI_API_KEY. The model id is configurable
(llm.model) because Google renames models often.
"""

from __future__ import annotations

import json
import logging
import time

import httpx

log = logging.getLogger(__name__)
BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class LlmError(Exception):
    pass


class LlmAuthError(LlmError):
    """Bad key / no access / unknown model: stop calling, retrying won't help."""


class GeminiClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        client: httpx.Client | None = None,
        sleep=time.sleep,
        retries: int = 3,
    ) -> None:
        self.api_key, self.model, self.retries, self._sleep = api_key, model, retries, sleep
        self._client = client or httpx.Client(timeout=30.0)

    def generate_json(self, system: str, user: str, schema: dict) -> dict:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 4096,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        url = f"{BASE}/{self.model}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        last: str = ""
        for attempt in range(self.retries + 1):
            try:
                r = self._client.post(url, headers=headers, json=body)
            except httpx.HTTPError as e:
                last = f"network error: {e!r}"
            else:
                if r.status_code in (401, 403, 404):
                    raise LlmAuthError(f"{r.status_code}: {_msg(r)}")
                if r.status_code == 400:
                    raise LlmError(f"400 bad request: {_msg(r)}")
                if r.status_code in (429, 500, 502, 503, 504):
                    last = f"{r.status_code}: {_msg(r)}"
                    wait = r.headers.get("retry-after")
                    if attempt < self.retries:
                        self._sleep(
                            float(wait) if wait and wait.isdigit() else 2 ** (attempt + 1) * 2
                        )
                    continue
                if r.status_code != 200:
                    raise LlmError(f"{r.status_code}: {_msg(r)}")
                return _parse(r.json())
            if attempt < self.retries:
                self._sleep(2 ** (attempt + 1))
        raise LlmError(f"gave up after {self.retries + 1} attempts ({last})")


def _msg(r: httpx.Response) -> str:
    try:
        return str(r.json().get("error", {}).get("message", r.text))[:300]
    except ValueError:
        return r.text[:300]


def _parse(data: dict) -> dict:
    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        raise LlmError(f"prompt blocked: {block}")
    cands = data.get("candidates") or []
    if not cands:
        raise LlmError("no candidates in response")
    c = cands[0]
    if c.get("finishReason") == "MAX_TOKENS":
        raise LlmError("response truncated (MAX_TOKENS)")
    text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts", []))
    try:
        return json.loads(text)
    except ValueError as e:
        raise LlmError(f"response is not valid JSON: {text[:120]!r}") from e
