"""One small client for any server that speaks the OpenAI chat format.

That covers Groq, Gemini, OpenAI, Ollama and llama.cpp, so the model is a setting, not code.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

import httpx


class ModelError(Exception):
    """The model could not be reached or gave no text."""


@dataclass
class Model:
    base_url: str
    name: str
    api_key: str = ""
    timeout: float = 60.0
    extra: dict | None = None  # extra request fields, such as {"reasoning_effort": "low"}

    async def chat(self, messages: list[dict], temperature: float) -> str:
        body = {"model": self.name, "messages": messages, "temperature": temperature, **(self.extra or {})}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=self.timeout) as http:
            for attempt in range(4):
                try:
                    r = await http.post(f"{self.base_url.rstrip('/')}/chat/completions", json=body, headers=headers)
                except httpx.HTTPError as e:
                    problem, wait = f"The model could not be reached ({type(e).__name__}).", 1.0
                else:
                    if r.status_code == 200:
                        text = r.json()["choices"][0]["message"].get("content")
                        if text:
                            return text
                        problem, wait = "The model returned an empty answer.", 0.0
                    elif r.status_code == 429 or r.status_code >= 500:
                        problem = "The model is rate limited." if r.status_code == 429 else "The model had an error."
                        try:
                            wait = min(float(r.headers.get("retry-after", 2**attempt)), 20.0)
                        except ValueError:
                            wait = 2.0**attempt
                    else:
                        raise ModelError(f"The model refused the request (HTTP {r.status_code}).")
                if attempt < 3:
                    await asyncio.sleep(wait + random.random() / 2)
        raise ModelError(problem)
