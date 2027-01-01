"""Optional OpenAI-compatible text endpoint; never called by baselines."""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener, urlopen


class CompatibleTextModel:
    def __init__(self, endpoint: str, model_id: str, key_env: str = "DASHSCOPE_API_KEY",
                 max_tokens: int = 2048, max_input_tokens: int = 4096,
                 timeout: int = 30, max_requests: int = 60,
                 budget_yuan: float = 1.0, ledger_path: str | Path | None = None,
                 json_mode: bool = False) -> None:
        if not endpoint.startswith("https://") and not endpoint.startswith("http://127.0.0.1:"):
            raise ValueError("endpoint must be HTTPS or local loopback")
        if not model_id or max_tokens < 1 or max_input_tokens < 1 or timeout < 1 or max_requests < 1 or budget_yuan <= 0:
            raise ValueError("invalid model configuration")
        self.endpoint = endpoint
        self.model_id = model_id
        self.key_env = key_env
        self.max_tokens = max_tokens
        self.max_input_tokens = max_input_tokens
        self.timeout = timeout
        self.max_requests = max_requests
        self.budget_yuan = budget_yuan
        self.ledger_path = Path(ledger_path) if ledger_path else None
        self.json_mode = json_mode
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_yuan = 0.0
        self.ledger: list[dict] = []

    def complete(self, prompt: str) -> str:
        input_bound = len(prompt.encode("utf-8")) + 512
        if input_bound > self.max_input_tokens:
            raise RuntimeError("input conservative token bound exceeded")
        request_upper = (self.max_input_tokens * 0.8 + self.max_tokens * 2.7) / 1_000_000
        if self.calls >= self.max_requests or self.cost_yuan + request_upper > self.budget_yuan:
            raise RuntimeError("pre-call request or cost budget exceeded")
        key = os.environ.get(self.key_env)
        if not key and not self.endpoint.startswith("http://127.0.0.1:"):
            raise RuntimeError("model API key is unavailable")
        payload = {"model": self.model_id, "messages": [{"role": "user", "content": prompt}],
                   "temperature": 0, "max_tokens": self.max_tokens,
                   "enable_thinking": False, "enable_search": False}
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        request = Request(self.endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers)
        opener = build_opener(ProxyHandler({})).open if self.endpoint.startswith("http://127.0.0.1:") else urlopen
        try:
            with opener(request, timeout=self.timeout) as response:
                value = json.loads(response.read())
        except Exception:
            raise RuntimeError("model request failed; experiment stopped") from None
        content = value["choices"][0]["message"]["content"]
        if type(content) is not str:
            raise ValueError("model returned non-text content")
        usage = value.get("usage", {})
        if type(usage.get("prompt_tokens")) is not int or type(usage.get("completion_tokens")) is not int:
            raise RuntimeError("model usage missing; experiment stopped")
        prompt_tokens = usage["prompt_tokens"]
        completion_tokens = usage["completion_tokens"]
        if prompt_tokens > self.max_input_tokens or completion_tokens > self.max_tokens:
            raise RuntimeError("provider usage exceeded configured token limit")
        cost = (prompt_tokens * 0.8 + completion_tokens * 2.7) / 1_000_000
        if self.cost_yuan + cost > self.budget_yuan:
            raise RuntimeError("actual cost budget exceeded")
        self.calls += 1
        self.input_tokens += prompt_tokens
        self.output_tokens += completion_tokens
        self.cost_yuan += cost
        self.ledger.append({"call": self.calls, "input_tokens": prompt_tokens,
                            "output_tokens": completion_tokens, "cost_yuan": cost})
        if self.ledger_path:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            self.ledger_path.write_text(json.dumps(self.ledger, indent=2) + "\n", encoding="utf-8")
        return content
