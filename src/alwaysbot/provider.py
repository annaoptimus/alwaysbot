"""OpenAI-compatible chat call, with fallback."""

from __future__ import annotations

import contextvars
import json
import os
import urllib.error
import urllib.request

from alwaysbot.vault import mask_text, redact_data

# Usage meter of the reply being prepared in this thread (tokens sent and received).
_meter: contextvars.ContextVar = contextvars.ContextVar("alwaysbot_meter", default=None)
_USAGE_KEY = "_alwaysbot_usage"


def start_meter() -> dict:
    """Start counting the tokens used by the model calls of this thread, until take_meter()."""
    meter = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0, "estimated_calls": 0}
    _meter.set(meter)
    return meter


def take_meter() -> dict | None:
    meter = _meter.get()
    _meter.set(None)
    return meter


def _size(value) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    try:
        return len(json.dumps(value, ensure_ascii=False))
    except (TypeError, ValueError):
        return 0


def _int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def note_usage(usage, messages: list[dict], message) -> None:
    """Add one model call to the meter: the provider's own token counts, or an estimate when it gives none."""
    meter = _meter.get()
    if meter is None:
        return
    meter["calls"] += 1
    prompt = completion = total = None
    if isinstance(usage, dict):
        prompt = _int(usage.get("prompt_tokens", usage.get("input_tokens")))
        completion = _int(usage.get("completion_tokens", usage.get("output_tokens")))
        total = _int(usage.get("total_tokens"))
    if prompt is None and completion is None and not total:
        chars_in = sum(_size(m.get("content")) for m in messages if isinstance(m, dict))
        if isinstance(message, dict):
            chars_out = _size(message.get("content")) + _size(message.get("tool_calls"))
        else:
            chars_out = _size(message)
        prompt = (chars_in + 3) // 4
        completion = (chars_out + 3) // 4
        total = prompt + completion
        meter["estimated_calls"] += 1
    else:
        prompt = prompt or 0
        completion = completion or 0
        if not total:
            total = prompt + completion
    meter["prompt_tokens"] += prompt
    meter["completion_tokens"] += completion
    meter["total_tokens"] += total
    if isinstance(usage, dict):
        cost = None
        for key in ("cost", "total_cost", "cost_usd"):
            raw = usage.get(key)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                number = float(raw)
            except (TypeError, ValueError):
                continue
            if number > 0 and number < 1_000_000_000:
                cost = number
                break
        if cost:
            meter["cost"] = float(meter.get("cost") or 0) + cost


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
        detail = mask_text(detail, [api_key])
        raise ProviderError("HTTP " + str(exc.code) + " from " + url + ": " + detail) from exc
    except urllib.error.URLError as exc:
        raise ProviderError(mask_text("cannot reach " + url + ": " + str(exc.reason), [api_key])) from exc
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError("unexpected provider response") from exc
    # Keep the provider's token counts with the message; complete() takes them out again.
    if isinstance(message, dict) and isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
        message = dict(message)
        message[_USAGE_KEY] = payload["usage"]
    return message


def resolve_api_key(target: dict, vault=None) -> str:
    """The key used to call the provider. The model never receives this value."""
    name = str((target or {}).get("api_key_env") or "").strip()
    if vault is not None and name:
        found = vault.get(name) or ""
        if found:
            return found
    if name:
        found = os.environ.get(name, "")
        if found:
            return found
    inline = (target or {}).get("api_key")
    return inline if isinstance(inline, str) else ""


def _known_secrets(api_key: str, vault) -> list[str]:
    secrets = [api_key] if api_key else []
    if vault is not None:
        try:
            secrets.extend(vault.plaintext_values())
        except OSError:
            pass
    return secrets


def complete(targets: list[dict], messages: list[dict], tools=None, post=post_chat, vault=None) -> tuple[dict, dict]:
    if not targets:
        raise ProviderError("no provider configured")
    errors = []
    for target in targets:
        api_key = resolve_api_key(target, vault)
        if not api_key:
            errors.append(target.get("model", "?") + ": missing API key")
            continue
        secrets = _known_secrets(api_key, vault)
        outgoing = redact_data(messages, secrets)
        try:
            try:
                message = post(target["base_url"], api_key, target["model"], outgoing, tools)
            except ProviderError:
                if not tools:
                    raise
                message = post(target["base_url"], api_key, target["model"], outgoing, None)
            except TypeError:
                message = post(target["base_url"], api_key, target["model"], outgoing)
            if isinstance(message, str):
                message = {"role": "assistant", "content": message}
            usage = message.pop(_USAGE_KEY, None) if isinstance(message, dict) else None
            note_usage(usage, outgoing, message)
            return message, target
        except ProviderError as exc:
            errors.append(mask_text(str(exc), secrets))
    if errors and all("missing API key" in item for item in errors):
        raise ProviderError("Les clés MiniMax et DeepSeek manquent. Ajoute-les dans le coffre, puis relance.")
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
