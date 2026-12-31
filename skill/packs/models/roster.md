---
pack: models
mode: models
resolved_at: 2026-12-30
description: >
  Mode 1 roster — the latest and greatest model per lab (newest model in the lab's top
  price tier), resolved live from the OpenRouter catalog by scripts/resolve_models.py.
  Re-run `python3 scripts/resolve_models.py --write` to refresh. Chair = Claude Opus (native).
---

# Models Roster (resolved 2026-12-30)

| Seat | OpenRouter model id | Lab | Released | USD per M tokens (in / out) |
|------|---------------------|-----|----------|-----------------------------|
| GPT-6.3 Astra | `openai/gpt-6.3-astra` | openai | 2026-12-11 | $8 / $40 |
| Gemini 4 Carbon | `google/gemini-4-carbon` | google | 2026-11-10 | $4 / $20 |
| Grok 4.7 | `x-ai/grok-4.7` | x-ai | 2026-09-21 | $2 / $6 |
| Claude Fable 5.2 | `anthropic/claude-fable-5.2` | anthropic | 2026-11-09 | $8 / $40 |
| DeepSeek V4 Pro 0813 | `deepseek/deepseek-v4-pro-0813` | deepseek | 2026-08-12 | $1.32 / $3.96 |

**Chairman:** Claude Opus (native `Agent`, not OpenRouter).

To pin a seat by hand, edit the `model_id` in the JSON block below; the next
`--write` replaces it.

```json
{
  "resolved_at": "2026-12-30",
  "seats": [
    {
      "vendor": "openai",
      "model_id": "openai/gpt-6.3-astra",
      "label": "GPT-6.3 Astra",
      "released": "2026-12-11",
      "usd_per_m": [
        8.0,
        40.0
      ]
    },
    {
      "vendor": "google",
      "model_id": "google/gemini-4-carbon",
      "label": "Gemini 4 Carbon",
      "released": "2026-11-10",
      "usd_per_m": [
        4.0,
        20.0
      ]
    },
    {
      "vendor": "x-ai",
      "model_id": "x-ai/grok-4.7",
      "label": "Grok 4.7",
      "released": "2026-09-21",
      "usd_per_m": [
        2.0,
        6.0
      ]
    },
    {
      "vendor": "anthropic",
      "model_id": "anthropic/claude-fable-5.2",
      "label": "Claude Fable 5.2",
      "released": "2026-11-09",
      "usd_per_m": [
        8.0,
        40.0
      ]
    },
    {
      "vendor": "deepseek",
      "model_id": "deepseek/deepseek-v4-pro-0813",
      "label": "DeepSeek V4 Pro 0813",
      "released": "2026-08-12",
      "usd_per_m": [
        1.32,
        3.96
      ]
    }
  ],
  "chair": {
    "label": "Claude Opus",
    "native": true
  }
}
```
