# Provider System

AlwaysBot supports any LLM API. New models require only a config change.

## Configuration

All providers are defined in `configs/providers.yml` (or environment).

### Built-in Providers

| Provider     | ID           | Notes                          |
|--------------|--------------|--------------------------------|
| DeepSeek     | deepseek     | Excellent price/performance    |
| Qwen         | qwen         | Alibaba, very cheap Flash models |
| Xiaomi MiMo  | mimo         | Aggressive pricing             |
| Anthropic    | anthropic    | Claude Haiku / Sonnet / Opus   |
| OpenAI       | openai       | GPT series                     |
| xAI          | xai          | Grok                           |
| Gemini       | gemini       | Google                         |
| OpenRouter   | openrouter   | 200+ models                    |
| Local        | local        | Ollama / vLLM / llama.cpp      |

### Custom Providers (any OpenAI-compatible)

```yaml
custom_providers:
  - name: my-gpu-server
    base_url: http://192.168.1.10:8000/v1
    api_key: optional
    models:
      qwen3.5:27b:
        context_length: 32768
  - name: future-model
    base_url: https://api.newlab.com/v1
    api_key: ${FUTURE_API_KEY}
```

### Routing Strategies

```yaml
routing:
  default:
    provider: deepseek
    model: deepseek-v4-flash
  fallback:
    - provider: qwen
      model: qwen3.7-flash
    - provider: mimo
      model: mimo-v2.6-flash
  by_task:
    coding: 
      provider: deepseek
      model: deepseek-v4-pro
    reasoning:
      provider: anthropic
      model: claude-haiku-5.5
  smart:
    enabled: true
    cheap_model:
      provider: qwen
      model: qwen3.7-flash
    max_simple_chars: 200
```

### Adding a Future Model

1. Add a new entry under `custom_providers` or `built_in`.
2. Optionally set `context_length`.
3. Use it in routing.
4. No code change needed.

Context length is auto-detected from `/v1/models` when possible, with config override.
