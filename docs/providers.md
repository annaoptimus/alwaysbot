# Provider System

AlwaysBot supports the same providers as Hermes (and any future OpenAI-compatible endpoint). New models = config only.

## Built-in / First-class Providers

| Provider | ID | Notes |
|----------|----|-------|
| OpenRouter | openrouter | 200+ models, routing |
| Fireworks AI | fireworks | Fast open models |
| Anthropic | anthropic | Claude (API or Claude Code auth) |
| xAI | xai | Grok |
| DeepSeek | deepseek | Excellent price/perf |
| MiniMax | minimax | Global |
| MiniMax (China) | minimax-cn | China endpoint |
| OpenCode Zen | opencode-zen | |
| OpenCode Go | opencode-go | |
| NVIDIA NIM | nvidia | |
| Ollama Cloud | ollama-cloud | |
| LM Studio | lmstudio | Local |
| Xiaomi MiMo | xiaomi | |
| Arcee AI | arcee | |
| GMI Cloud | gmi | |
| Azure Foundry | azure-foundry | |
| Alibaba Cloud (Coding Plan) | alibaba-coding-plan | Subscription |
| Alibaba Cloud (Token Plan) | alibaba-token-plan | Subscription |
| Alibaba DashScope | alibaba | Qwen Cloud |
| CommandCode | commandcode | |
| DeepInfra | deepinfra | |
| Google AI Studio | gemini | |
| Hugging Face | huggingface | |
| Kilo Code | kilocode | |
| Kimi / Moonshot | kimi-coding | |
| Kimi (China) | kimi-coding-cn | |
| Meta Model API | meta | |
| Nebius Token Factory | nebius | |
| NovitaAI | novita | |
| OpenAI API | openai | |
| Qwen Cloud | qwen / alibaba | |
| Ramp Router | ramp-router | |
| StepFun Step Plan | stepfun | |
| Tencent TokenHub | tencent-tokenhub | |
| Tencent TokenPlan | tencent-tokenplan | |
| Upstage Solar | upstage | |
| Vercel AI Gateway | ai-gateway | |
| Z.AI (GLM) | zai | |
| Nous Portal | nous | Subscription |
| OpenAI Codex | openai-codex | ChatGPT OAuth |
| GitHub Copilot | copilot | |

## Custom Providers (any OpenAI-compatible)

Any OpenAI-compatible endpoint (base_url + api_key + model).

```yaml
custom_providers:
  - name: my-server
    base_url: http://localhost:8000/v1
  - name: future-lab
    base_url: https://api.newlab.com/v1
    api_key: ${FUTURE_KEY}
```

## Specialized APIs (media, tools, etc.)

APIs non OpenAI-compatible (Higgsfield pour images/vidéos, autres services génératifs, etc.) sont intégrées comme **outils / plugins**, pas comme providers LLM principaux.

- Higgsfield : génération image/vidéo (API async)
- Autres APIs spécialisées : ajoutées via le système d'outils
- Le bot peut appeler ces outils pendant ses tours

Exemple d'ajout :
```yaml
tools:
  - name: higgsfield
    type: http
    base_url: https://api.higgsfield.ai
    auth: ${HIGGSFIELD_KEY}
```

## Routing & Subscriptions

Subscriptions (MiniMax M Plan, Alibaba Coding/Token Plan, Claude Max, etc.) are treated as normal providers with their API key. Quotas are handled at the routing / monitoring layer.

See `configs/providers.example.yml` for a full example.
