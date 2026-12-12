"""OpenAI-compatible chat call, with fallback."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class ProviderError(Exception):
    pass


def post_chat(base_url: str, api_key: str, model: str, messages: list[dict], tools=None, timeout: int = 90) -> dict:
    url = base_url.rstrip("/") + "/chat/completions"
    body = {"model": model, "messages": messages}
    if tools:
        body["tools"] = tools
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise ProviderError("HTTP " + str(exc.code) + " from " + url + ": " + detail) from exc
    except urllib.error.URLError as exc:
        raise ProviderError("cannot reach " + url + ": " + str(exc.reason)) from exc
    try:
        return payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError("unexpected provider response") from exc


def complete(targets: list[dict], messages: list[dict], tools=None, post=post_chat) -> tuple[dict, dict]:
    if not targets:
        raise ProviderError("no provider configured")
    errors = []
    for target in targets:
        api_key = os.environ.get(target.get("api_key_env") or "", "") or target.get("api_key") or ""
        if not api_key:
            errors.append(target.get("model", "?") + ": missing API key")
            continue
        try:
            try:
                message = post(target["base_url"], api_key, target["model"], messages, tools)
            except ProviderError:
                if not tools:
                    raise
                message = post(target["base_url"], api_key, target["model"], messages, None)
            except TypeError:
                message = post(target["base_url"], api_key, target["model"], messages)
            if isinstance(message, str):
                message = {"role": "assistant", "content": message}
            return message, target
        except ProviderError as exc:
            errors.append(str(exc))
    if errors and all("missing API key" in item for item in errors):
        raise ProviderError("Les clés MiniMax et DeepSeek ne sont pas dans le fichier .env. Ajoute-les, puis relance.")
    raise ProviderError("all providers failed: " + " | ".join(errors))


KNOWN_MODELS = (
    ("minimax", "MiniMax"),
    ("deepseek", "DeepSeek"),
    ("qwen", "Qwen"),
    ("xiaomi", "Xiaomi"),
    ("mimo", "Xiaomi"),
    ("z.ai", "Z.ai"),
    ("zhipu", "Z.ai"),
    ("glm", "Z.ai"),
    ("anthropic", "Claude"),
    ("claude", "Claude"),
    ("openai", "GPT"),
    ("gpt", "GPT"),
    ("gemini", "Gemini"),
)


def model_label(target: dict | None) -> str:
    """A short, readable name of the provider that answered: MiniMax, DeepSeek, or the model id."""
    if not target:
        return ""
    model = str(target.get("model") or "").strip()
    base = str(target.get("base_url") or "").lower()
    for needle, name in KNOWN_MODELS:
        if needle in model.lower():
            return name
    for needle, name in KNOWN_MODELS:
        if needle in base:
            return name
    return model
