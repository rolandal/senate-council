#!/usr/bin/env python3
"""Dispatch one Council prompt to every model seat in parallel via OpenRouter.

Usage:
  python3 council_models.py --prompt-file framed.txt [--roster <roster.md>]
                            [--timeout 90] [--seats 4] [--retries 1] [--max-tokens 16000]

Without --roster it dispatches <council home>/roster.md if a refresh has been saved
there (resolve_models.py --write), else the bundled packs/models/roster.md.
<council home> is $COUNCIL_HOME, default ~/.claude/council.

Prints a JSON array, one object per seat:
  [{"seat":0,"label":"GPT-5.1","model_id":"openai/gpt-5.1","ok":true,
    "content":"...","latency_ms":1234,"error":null,"attempts":1,
    "usage":{"prompt_tokens":123,"completion_tokens":45,"total_tokens":168}}, ...]

Stdlib only (urllib + asyncio + threads). Graceful degradation: a failed seat
returns ok=false with the error string from its LAST attempt and never raises;
the caller proceeds as long as >=3 seats are ok (or every seat, on a roster of
fewer than 3). A null or blank answer is a failure, not a success. --retries sets
the number of EXTRA attempts per seat after a failure (default 1 = try twice
total), with a 1.5*attempt second backoff between attempts; a 4xx other than
408/429 is permanent (a retired model id is a 404) and is not retried. Every seat
result also carries "kind": "model", "attempts" (int), "usage" (the OpenRouter
usage dict, or null) and "http_status" (of the last failure, or null). The key is never printed: it is redacted from error text.

Every call carries max_tokens (reasoning + answer). Uncapped, OpenRouter prices a call
at the model's full output limit and answers 402 when the balance cannot cover that
worst case, which silently removes the most expensive seats first. An HTTP error keeps
the API's own message ("Add credits, or lower max_tokens ...") in the seat's error text.
A seat refused with 402 while its siblings were in flight gets one more turn alone.
"""
import argparse
import asyncio
import json
import os
import re
import time
import urllib.request
import urllib.error
from pathlib import Path

from tally_ballots import parse_ballot

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
KEYFILE = Path.home() / ".claude" / ".openrouter-key"
BUNDLED_ROSTER = Path(__file__).resolve().parent.parent / "packs" / "models" / "roster.md"
MIN_OK = 3
MAX_TOKENS = 16000   # per call, reasoning included; --max-tokens overrides


def default_roster():
    """The refreshed roster in the council home if there is one, else the bundled one."""
    home = Path(os.environ.get("COUNCIL_HOME") or Path.home() / ".claude" / "council")
    refreshed = home / "roster.md"
    return refreshed if refreshed.is_file() else BUNDLED_ROSTER

# Kept identical to the "Ballot Instruction" block in packs/senate/prompts.md (a test
# enforces it), so model seats and native seats are told the same thing.
BALLOT_INSTRUCTION = """

After your analysis, end with EXACTLY one ballot line in this format:
BALLOT: stance=<your position> | confidence=<1-5> | reason=<one short line>

- stance: the option/verdict you back, matching the ballot spec in the framed
  question (a named option, YES/NO, or your own one-phrase position if the
  ballot is open). Use ABSTAIN only if you genuinely cannot take a side.
- confidence: 1 (weak lean) to 5 (would stake your reputation).
- reason: one line — the single load-bearing reason for your stance.
Put nothing after the ballot line."""


def build_prompt(prompt, ballot):
    """Append the standard ballot instruction when running a Senate convene."""
    return prompt + BALLOT_INSTRUCTION if ballot else prompt


def _clean_key(raw):
    """Strip the key; refuse one with whitespace inside. http.client would otherwise
    quote the whole Authorization header, key included, in its error message."""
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


def load_roster(path):
    """Parse the fenced ```json block in roster.md -> dict with 'seats' and 'chair'."""
    text = Path(path).read_text()
    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if not m:
        raise SystemExit(f"No ```json roster block found in {path}. Run resolve_models.py --write first.")
    return json.loads(m.group(1))


def _request(model_id, prompt, key, timeout):
    """Blocking POST to OpenRouter; returns the parsed response body."""
    payload = json.dumps({
        "model": model_id,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": MAX_TOKENS,
    }).encode()
    req = urllib.request.Request(
        CHAT_URL, data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _content_of(data):
    """The answer text of a chat/completions body. Some providers return a list of
    text parts. A null or blank answer raises, so the seat is retried and then
    reported as failed instead of counting as a senator who said nothing."""
    content = data["choices"][0]["message"].get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        raise ValueError("empty content in model response")
    return content


def _post(model_id, prompt, key, timeout):
    """Returns (content, usage_dict_or_None); raises on a transport error or an empty answer."""
    data = _request(model_id, prompt, key, timeout)
    return _content_of(data), data.get("usage")


def _is_permanent(e):
    """A 4xx other than 408/429 fails the same way every time (a retired model id is a 404)."""
    return isinstance(e, urllib.error.HTTPError) and 400 <= e.code < 500 and e.code not in (408, 429)


def _api_message(e):
    """The message OpenRouter put in an HTTP error body, on one line; '' if there is none."""
    try:
        message = json.loads(e.read().decode())["error"]["message"]
    except Exception:  # noqa: BLE001 — no body, not JSON, or not the expected shape
        return ""
    return " ".join(str(message).split())[:300]


def _describe(e, key):
    """Error text for the result row, with the key removed if a library echoed it."""
    text = f"{type(e).__name__}: {e}"
    if isinstance(e, urllib.error.HTTPError):
        detail = _api_message(e)
        if detail:
            text += f" — {detail}"
    return text.replace(key, "[redacted]") if key else text


def _call_with_retries(model_id, prompt, key, timeout, retries):
    """Blocking. Calls _post up to (retries + 1) times with 1.5*attempt backoff
    between attempts, stopping early on a permanent error. Returns
    (content, usage, attempts, error, http_status) — error is None on success, else
    the string form of the LAST exception seen, with its HTTP status if it had one.
    """
    attempts = 0
    last_err = None
    status = None
    max_attempts = max(1, retries + 1)
    while attempts < max_attempts:
        attempts += 1
        try:
            content, usage = _post(model_id, prompt, key, timeout)
            return content, usage, attempts, None, None
        except Exception as e:  # noqa: BLE001 — graceful degradation is the whole point
            last_err = _describe(e, key)
            status = e.code if isinstance(e, urllib.error.HTTPError) else None
            if _is_permanent(e):
                break
            if attempts < max_attempts:
                time.sleep(1.5 * attempts)
    return None, None, attempts, last_err, status


async def query_model(seat, prompt, key, timeout, retries=1):
    """Run one seat; never raises. Returns the seat result dict."""
    start = time.time()
    out = {"seat": seat["_i"], "label": seat["label"], "kind": "model", "model_id": seat["model_id"],
           "ok": False, "content": "", "latency_ms": 0, "error": None, "ballot": None,
           "attempts": 0, "usage": None, "http_status": None}
    try:
        content, usage, attempts, err, out["http_status"] = await asyncio.to_thread(
            _call_with_retries, seat["model_id"], prompt, key, timeout, retries,
        )
        out["attempts"] = attempts
        if err is None:
            out["ok"] = True
            out["content"] = content
            out["usage"] = usage
            out["ballot"] = parse_ballot(content)
        else:
            out["error"] = err
    except Exception as e:  # noqa: BLE001 — graceful degradation is the whole point
        out["error"] = _describe(e, key)
    out["latency_ms"] = int((time.time() - start) * 1000)
    return out


async def run_council(prompt, seats, key, timeout, retries=1):
    tasks = [query_model(s, prompt, key, timeout, retries) for s in seats]
    results = list(await asyncio.gather(*tasks))
    if len(seats) > 1:
        # OpenRouter holds every in-flight call's worst-case cost against the balance, so
        # on a small balance a seat (the dearest first) is refused with 402 only because
        # its siblings were still running. They have settled now: give each refused seat
        # one more turn, alone. A seat that is refused again stays failed.
        for i, first in enumerate(results):
            if first["http_status"] == 402:
                again = await query_model(seats[i], prompt, key, timeout, retries)
                again["attempts"] += first["attempts"]
                again["latency_ms"] += first["latency_ms"]
                results[i] = again
    return results


def main():
    global MAX_TOKENS
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--roster", help="roster file (default: the council home's, else the bundled one)")
    ap.add_argument("--timeout", type=int, default=90)
    ap.add_argument("--seats", type=int, default=0, help="limit to first N seats (0 = all)")
    ap.add_argument("--retries", type=int, default=1,
                    help="extra attempts per seat after a failure (default 1 = try twice total)")
    ap.add_argument("--ballot", action="store_true",
                    help="append the Senate ballot instruction to the prompt")
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS,
                    help=f"output cap per call, reasoning included (default {MAX_TOKENS})")
    args = ap.parse_args()
    if args.max_tokens < 1:
        raise SystemExit("--max-tokens must be a positive number.")
    MAX_TOKENS = args.max_tokens

    prompt = Path(args.prompt_file).read_text()
    prompt = build_prompt(prompt, args.ballot)
    args.roster = args.roster or str(default_roster())
    roster = load_roster(args.roster)
    seats = roster["seats"]
    if args.seats:
        seats = seats[: args.seats]
    if not seats:
        raise SystemExit(f"The roster at {args.roster} has no seats. Run resolve_models.py --write first.")
    for i, s in enumerate(seats):
        s["_i"] = i

    key = load_key()
    results = asyncio.run(run_council(prompt, seats, key, args.timeout, args.retries))
    ok = [r for r in results if r["ok"]]
    need = min(MIN_OK, len(results))   # a Mixed preset seats a single model
    if len(ok) < need:
        # still print results so the caller can show errors, but flag via exit code
        print(json.dumps(results, indent=2))
        raise SystemExit(f"Only {len(ok)}/{len(results)} seats succeeded (need >= {need}).")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
