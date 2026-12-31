#!/usr/bin/env python3
"""Resolve the latest and greatest model per lab from OpenRouter's live catalog.

Usage:
  python3 resolve_models.py            # print the resolved roster JSON to stdout
  python3 resolve_models.py --write    # also save it to <council home>/roster.md
  python3 resolve_models.py --write --out ../packs/models/roster.md   # maintainer: refresh the bundled one

Stdlib only. Reads the OpenRouter key via load_key() (env OPENROUTER_API_KEY or
~/.claude/.openrouter-key).

"Latest and greatest", per lab: take the lab's current wave (everything released
within WAVE_DAYS of its newest model), find the top price tier in it (price is the
only capability signal the catalog carries), and seat the newest model in that tier
that actually answers a chat call with this key. See rank_flagships().

<council home> is $COUNCIL_HOME, default ~/.claude/council. A refresh is saved there,
never into the git checkout the skill is installed from; council_models.py and
detect-providers.sh prefer that copy over the bundled packs/models/roster.md.
"""
import argparse
import datetime
import json
import os
import re
import sys
import urllib.request
import urllib.error
from pathlib import Path

MODELS_URL = "https://openrouter.ai/api/v1/models"
KEYFILE = Path.home() / ".claude" / ".openrouter-key"
BUNDLED_ROSTER = Path(__file__).resolve().parent.parent / "packs" / "models" / "roster.md"

# Target seats: 4 core labs + one breadth seat (first of the breadth vendors found).
CORE_VENDORS = ["openai", "google", "x-ai", "anthropic"]
BREADTH_VENDORS = ["deepseek", "meta-llama", "mistralai"]

WAVE_DAYS = 120   # a lab's current lineup: released this close to its newest model
TIER_BAND = 0.8   # within 20% of the wave's top price = the same tier (a successor is
                  # often priced a little under its predecessor; real tiers sit further apart)
MIN_SEATS = 3     # the dispatcher's quorum: never save a roster smaller than this

EXCLUDE = re.compile(
    # word-boundaried so 'mini' matches 'gpt-5.1-mini' but NOT 'gemini'
    r"(\bmini\b|\bnano\b|\bflash\b|flash-lite|-lite\b|\blite\b|\bsmall\b|\btiny\b|"
    r"\bbuild\b|\bexp\b|\bbeta\b|\balpha\b|\bdraft\b|chat-latest|\bgemma\b|\bgpt-oss\b|"
    r"\blyria\b|customtools|\bclip\b|"
    # not general-purpose seats: restricted security models, speed tiers, vision-first
    r"\bcyber\b|\bfast\b|pixtral|"
    r"embed|vision|image|\btts\b|whisper|moderation|guard|\bfree\b|audio|rerank|online|search)",
    re.I,
)


def council_home():
    """Per-user council state (refreshed roster, private overlay), outside any checkout."""
    return Path(os.environ.get("COUNCIL_HOME") or Path.home() / ".claude" / "council")
VENDOR_LABEL = {
    "openai": "GPT", "google": "Gemini", "x-ai": "Grok",
    "anthropic": "Claude", "deepseek": "DeepSeek",
    "meta-llama": "Llama", "mistralai": "Mistral",
}


def _clean_key(raw):
    """Strip the key; refuse one with whitespace inside (see council_models.py)."""
    key = raw.strip()
    if any(c.isspace() for c in key):
        raise SystemExit("The OpenRouter key contains whitespace or a line break. Keep the key alone, "
                         "on one line, in ~/.claude/.openrouter-key. (Value not shown.)")
    return key


def load_key():
    key = os.environ.get("OPENROUTER_API_KEY")
    if key and key.strip():
        return _clean_key(key)
    if KEYFILE.is_file():
        k = _clean_key(KEYFILE.read_text())
        if k:
            return k
    raise SystemExit(
        "No OpenRouter key. Set OPENROUTER_API_KEY or create ~/.claude/.openrouter-key "
        "(chmod 600). Get a key at https://openrouter.ai/keys"
    )


def fetch_models():
    req = urllib.request.Request(
        MODELS_URL, headers={"Authorization": f"Bearer {load_key()}"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())["data"]


def _pretty_label(vendor, model_id):
    """Derive a human label like 'GPT-5.1' or 'Claude Sonnet 4.6' from the id."""
    base = VENDOR_LABEL.get(vendor, vendor.title())
    tail = model_id.split("/", 1)[-1]
    # strip vendor word duplicated in slug, tidy separators
    tail = re.sub(r"^(gpt|gemini|grok|claude|deepseek|llama|mistral)[-_]?", "", tail, flags=re.I)
    tail = tail.replace("-", " ").strip()
    return f"{base} {tail}".strip()


CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


def _probe_chat(model_id, key, timeout=25):
    """Return True iff the model actually answers a minimal chat/completions call.
    Drops catalog ids that 404 or return a non-parseable body (e.g. some preview /
    reasoning-only models) so the roster only contains models our dispatcher can use."""
    payload = json.dumps({
        "model": model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 16,
    }).encode()
    req = urllib.request.Request(
        CHAT_URL, data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        return bool(data.get("choices"))
    except Exception:
        return False


def is_chat_servable(model_id):
    return _probe_chat(model_id, load_key())


def _usd_per_m(m):
    """[input, output] price in USD per million tokens. Unknown or variable pricing is 0."""
    prices = []
    for field in ("prompt", "completion"):
        try:
            prices.append(round(max(float((m.get("pricing") or {}).get(field) or 0), 0.0) * 1e6, 4))
        except (TypeError, ValueError):
            prices.append(0.0)
    return prices


def _price(m):
    return sum(_usd_per_m(m))


def _newest_first(models):
    return sorted(models, key=lambda m: (m.get("created") or 0, _price(m), m["id"]), reverse=True)


def rank_flagships(cands):
    """Order one lab's models from most to least "latest and greatest".

    The top price tier of the lab's current wave comes first, newest model first; then
    each lower tier of the same wave; then older waves, newest first, as a last resort.
    The caller walks this list and seats the first model that answers a probe, so a
    flagship this key cannot reach (restricted access) falls through on its own."""
    if not cands:
        return []
    wave_start = max(m.get("created") or 0 for m in cands) - WAVE_DAYS * 86400
    wave = [m for m in cands if (m.get("created") or 0) >= wave_start]
    older = [m for m in cands if (m.get("created") or 0) < wave_start]
    ranked = []
    while wave:
        floor = max(_price(m) for m in wave) * TIER_BAND - 1e-9
        ranked += _newest_first([m for m in wave if _price(m) >= floor])
        wave = [m for m in wave if _price(m) < floor]
    return ranked + _newest_first(older)


def pick_latest_per_vendor(models, vendors, validate=None):
    """Return {vendor: seat} with the first model in rank_flagships() order that is
    chat-servable. `validate(model_id) -> bool` checks servability; if None, validation
    is skipped (take the top-ranked) — unit tests pass None to stay offline."""
    out = {}
    for vendor in vendors:
        cands = [
            m for m in models
            if m.get("id", "").startswith(vendor + "/")
            and ":" not in m["id"]            # :batch / :tee / :free serve the same model
            and not EXCLUDE.search(m["id"])
        ]
        for m in rank_flagships(cands):
            if validate is None or validate(m["id"]):
                created = m.get("created")
                out[vendor] = {
                    "model_id": m["id"],
                    # the catalog's own name ("Anthropic: Claude Fable 5.2") minus the lab prefix
                    "label": (m.get("name") or "").split(": ", 1)[-1].strip() or _pretty_label(vendor, m["id"]),
                    "released": datetime.date.fromtimestamp(created).isoformat() if created else None,
                    "usd_per_m": _usd_per_m(m),
                }
                break
    return out


def resolve(date, validate=None):
    models = fetch_models()
    if validate is None:
        key = load_key()
        validate = lambda mid: _probe_chat(mid, key)
    core = pick_latest_per_vendor(models, CORE_VENDORS, validate)
    breadth = pick_latest_per_vendor(models, BREADTH_VENDORS, validate)
    seats = []
    for v in CORE_VENDORS:
        if v in core:
            seats.append({"vendor": v, **core[v]})
    # add first available breadth seat
    for v in BREADTH_VENDORS:
        if v in breadth:
            seats.append({"vendor": v, **breadth[v]})
            break
    return {
        "resolved_at": date,
        "seats": seats,
        "chair": {"label": "Claude Opus", "native": True},
    }


def _seat_row(s):
    usd = s.get("usd_per_m") or [0, 0]
    price = f"${usd[0]:g} / ${usd[1]:g}" if any(usd) else "—"
    return f"| {s['label']} | `{s['model_id']}` | {s['vendor']} | {s.get('released') or '—'} | {price} |"


def render_roster(data):
    seat_rows = "\n".join(_seat_row(s) for s in data["seats"])
    return f"""---
pack: models
mode: models
resolved_at: {data['resolved_at']}
description: >
  Mode 1 roster — the latest and greatest model per lab (newest model in the lab's top
  price tier), resolved live from the OpenRouter catalog by scripts/resolve_models.py.
  Re-run `python3 scripts/resolve_models.py --write` to refresh. Chair = Claude Opus (native).
---

# Models Roster (resolved {data['resolved_at']})

| Seat | OpenRouter model id | Lab | Released | USD per M tokens (in / out) |
|------|---------------------|-----|----------|-----------------------------|
{seat_rows}

**Chairman:** Claude Opus (native `Agent`, not OpenRouter).

To pin a seat by hand, edit the `model_id` in the JSON block below; the next
`--write` replaces it.

```json
{json.dumps(data, indent=2)}
```
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true",
                    help="save the roster (default: <council home>/roster.md)")
    ap.add_argument("--out", help="with --write: the file to save to instead")
    ap.add_argument("--date", help="resolution date YYYY-MM-DD (default: today)")
    args = ap.parse_args()
    try:
        date = datetime.date.fromisoformat(args.date).isoformat() if args.date else datetime.date.today().isoformat()
    except ValueError:
        raise SystemExit(f"--date must be YYYY-MM-DD, got {args.date!r}.")
    data = resolve(date)
    if args.write:
        target = Path(args.out) if args.out else council_home() / "roster.md"
        if len(data["seats"]) < MIN_SEATS:
            raise SystemExit(
                f"Only {len(data['seats'])} seat(s) resolved; a roster needs {MIN_SEATS}. "
                f"{target} was left unchanged. Check the key and the network, then retry.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_roster(data))
        print(f"Wrote {target} with {len(data['seats'])} seats.", file=sys.stderr)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
