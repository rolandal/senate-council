"""Tests for council_models.py — roster parsing + parallel dispatch with mocked POST."""
import sys
import json
import asyncio
import pathlib
import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "skill" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import council_models as cm  # noqa: E402

ROSTER_JSON = {
    "resolved_at": "2026-06-25",
    "seats": [
        {"vendor": "openai", "label": "GPT-5.1", "model_id": "openai/gpt-5.1"},
        {"vendor": "google", "label": "Gemini 3 Pro", "model_id": "google/gemini-3-pro"},
        {"vendor": "x-ai", "label": "Grok 4", "model_id": "x-ai/grok-4"},
        {"vendor": "anthropic", "label": "Claude", "model_id": "anthropic/claude-sonnet-4.6"},
    ],
    "chair": {"label": "Claude Opus", "native": True},
}


def write_roster(tmp_path):
    p = tmp_path / "roster.md"
    p.write_text("---\npack: models\n---\n\n```json\n" + json.dumps(ROSTER_JSON) + "\n```\n")
    return p


def test_load_roster(tmp_path):
    p = write_roster(tmp_path)
    data = cm.load_roster(p)
    assert len(data["seats"]) == 4
    assert data["seats"][0]["model_id"] == "openai/gpt-5.1"


def test_load_roster_rejects_missing_block(tmp_path):
    p = tmp_path / "bad.md"
    p.write_text("no json here")
    with pytest.raises(SystemExit):
        cm.load_roster(p)


def test_run_council_all_ok(monkeypatch):
    def fake_post(model_id, prompt, key, timeout):
        return f"opinion from {model_id}", None
    monkeypatch.setattr(cm, "_post", fake_post)
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    assert len(results) == 4
    assert all(r["ok"] for r in results)
    assert results[0]["content"] == "opinion from openai/gpt-5.1"
    assert all(isinstance(r["latency_ms"], int) for r in results)
    assert all(r["attempts"] == 1 for r in results)


def test_run_council_graceful_degradation(monkeypatch):
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)

    def flaky_post(model_id, prompt, key, timeout):
        if "grok" in model_id:
            raise TimeoutError("seat timed out")
        return "ok", None
    monkeypatch.setattr(cm, "_post", flaky_post)
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    ok = [r for r in results if r["ok"]]
    bad = [r for r in results if not r["ok"]]
    assert len(ok) == 3 and len(bad) == 1          # one seat failed, run survives
    assert "TimeoutError" in bad[0]["error"]
    assert bad[0]["model_id"] == "x-ai/grok-4"
    assert bad[0]["attempts"] == 2                 # default retries=1 -> 2 total attempts


def test_load_key_env(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "  sk-or-test  ")
    assert cm.load_key() == "sk-or-test"


def test_build_prompt_appends_ballot():
    assert "BALLOT: stance=" in cm.build_prompt("Q", True)
    assert cm.build_prompt("Q", False) == "Q"


def test_query_model_parses_ballot(monkeypatch):
    def fake_post(model_id, prompt, key, timeout):
        return "my analysis\nBALLOT: stance=Yes | confidence=4 | reason=upside", None
    monkeypatch.setattr(cm, "_post", fake_post)
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    assert results[0]["ballot"]["stance"] == "Yes"
    assert results[0]["ballot"]["confidence"] == 4
    assert results[0]["ballot"]["ok"] is True


def test_query_model_no_ballot_is_abstain(monkeypatch):
    monkeypatch.setattr(cm, "_post", lambda *a: ("no ballot here", None))
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"][:1])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    assert results[0]["ballot"]["ok"] is False


def test_usage_captured_when_present(monkeypatch):
    usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}

    def fake_post(model_id, prompt, key, timeout):
        return f"opinion from {model_id}", usage
    monkeypatch.setattr(cm, "_post", fake_post)
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    assert all(r["usage"] == usage for r in results)


def test_usage_null_when_absent(monkeypatch):
    def fake_post(model_id, prompt, key, timeout):
        return f"opinion from {model_id}", None
    monkeypatch.setattr(cm, "_post", fake_post)
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5))
    assert all(r["usage"] is None for r in results)


def test_seat_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)
    calls = {"n": 0}

    def flaky(model_id, prompt, key, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("first attempt failed")
        return "recovered", {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    monkeypatch.setattr(cm, "_post", flaky)
    seats = [dict(ROSTER_JSON["seats"][0], _i=0)]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5, retries=1))
    assert results[0]["ok"] is True
    assert results[0]["attempts"] == 2
    assert results[0]["content"] == "recovered"
    assert results[0]["usage"]["total_tokens"] == 15


def test_seat_retries_exhausted(monkeypatch):
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)

    def always_fail(model_id, prompt, key, timeout):
        raise TimeoutError("still failing")
    monkeypatch.setattr(cm, "_post", always_fail)
    seats = [dict(ROSTER_JSON["seats"][0], _i=0)]
    results = asyncio.run(cm.run_council("framed?", seats, "k", 5, retries=2))
    assert results[0]["ok"] is False
    assert results[0]["attempts"] == 3          # 1 initial + 2 retries
    assert "TimeoutError" in results[0]["error"]
    assert results[0]["usage"] is None


# ───────── review fixes: failures must look like failures ─────────

import re  # noqa: E402
import urllib.error  # noqa: E402


def _seats(n=None):
    seats = [dict(s, _i=i) for i, s in enumerate(ROSTER_JSON["seats"])]
    return seats[:n] if n else seats


def _body(content):
    return {"choices": [{"message": {"content": content}}], "usage": None}


def test_list_content_is_joined(monkeypatch):
    """Some providers return the answer as a list of text parts."""
    parts = [{"type": "text", "text": "Part one. "},
             {"type": "text", "text": "\nBALLOT: stance=A | confidence=3 | reason=r"}]
    monkeypatch.setattr(cm, "_request", lambda *a: _body(parts))
    r = asyncio.run(cm.run_council("q", _seats(1), "k", 5))[0]
    assert r["ok"] is True
    assert r["content"].startswith("Part one.")
    assert r["ballot"]["stance"] == "A"


@pytest.mark.parametrize("content", [None, "", "   ", []])
def test_blank_content_is_a_failed_seat(monkeypatch, content):
    """A null or empty answer used to count as ok=True and toward the minimum."""
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)
    calls = []

    def fake(*a):
        calls.append(1)
        return _body(content)
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), "k", 5, retries=1))[0]
    assert r["ok"] is False
    assert "empty content" in r["error"]
    assert len(calls) == 2          # worth one retry: providers do this transiently


def _http_error(code):
    return urllib.error.HTTPError("https://openrouter.ai", code, "nope", None, None)


def test_permanent_http_error_is_not_retried(monkeypatch):
    """A retired model id returns 404 every time; retrying only adds delay."""
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)

    def fake(*a):
        raise _http_error(404)
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), "k", 5, retries=3))[0]
    assert r["ok"] is False
    assert r["attempts"] == 1
    assert "404" in r["error"]


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr(cm.time, "sleep", lambda s: None)

    def fake(*a):
        raise _http_error(429)
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), "k", 5, retries=1))[0]
    assert r["attempts"] == 2


def test_error_text_never_contains_the_key(monkeypatch):
    """http.client quotes the whole Authorization header when a key holds a newline."""
    key = "sk-or-SECRETSECRET"

    def fake(model_id, prompt, k, timeout):
        raise ValueError(f"Invalid header value b'Bearer {k}'")
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), key, 5, retries=0))[0]
    assert key not in json.dumps(r)
    assert "[redacted]" in r["error"]


def test_load_key_rejects_a_key_file_with_a_second_line(monkeypatch, tmp_path):
    keyfile = tmp_path / "key"
    keyfile.write_text("sk-or-line1\n# my note\n")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(cm, "KEYFILE", keyfile)
    with pytest.raises(SystemExit) as e:
        cm.load_key()
    assert "sk-or-line1" not in str(e.value)


def test_rows_carry_kind_model(monkeypatch):
    monkeypatch.setattr(cm, "_request", lambda *a: _body("an answer"))
    assert asyncio.run(cm.run_council("q", _seats(1), "k", 5))[0]["kind"] == "model"


def _run_main(monkeypatch, tmp_path, capsys, *extra):
    prompt = tmp_path / "framed.txt"
    prompt.write_text("framed?")
    monkeypatch.setattr(cm, "load_key", lambda: "k")
    monkeypatch.setattr(sys, "argv", ["council_models.py", "--prompt-file", str(prompt),
                                      "--roster", str(write_roster(tmp_path)), *extra])
    cm.main()
    return json.loads(capsys.readouterr().out)


def test_one_seat_run_succeeds(monkeypatch, tmp_path, capsys):
    """Mixed presets seat a single model; a fixed minimum of 3 made that always exit non-zero."""
    monkeypatch.setattr(cm, "_request", lambda *a: _body("an answer"))
    rows = _run_main(monkeypatch, tmp_path, capsys, "--seats", "1")
    assert len(rows) == 1 and rows[0]["ok"] is True


def test_one_seat_run_fails_when_that_seat_fails(monkeypatch, tmp_path, capsys):
    def fake(*a):
        raise _http_error(404)
    monkeypatch.setattr(cm, "_request", fake)
    with pytest.raises(SystemExit) as e:
        _run_main(monkeypatch, tmp_path, capsys, "--seats", "1")
    assert e.value.code not in (0, None)


def test_ballot_instruction_matches_the_senate_pack():
    """Model seats and native seats must be told the same thing about ballots."""
    text = (SCRIPTS.parent / "packs" / "senate" / "prompts.md").read_text()
    block = re.search(r"## Ballot Instruction.*?```\n(.*?)\n```", text, re.S).group(1)
    assert cm.BALLOT_INSTRUCTION.strip() == block.strip()


# ---------------------------------------------------------------------------
# Which roster: a refreshed copy in the council home beats the bundled one
# ---------------------------------------------------------------------------
def test_default_roster_is_the_bundled_one_until_a_refresh_exists(monkeypatch, tmp_path):
    monkeypatch.setenv("COUNCIL_HOME", str(tmp_path))
    assert cm.default_roster() == cm.BUNDLED_ROSTER


def test_default_roster_prefers_the_refreshed_copy(monkeypatch, tmp_path):
    monkeypatch.setenv("COUNCIL_HOME", str(tmp_path))
    refreshed = write_roster(tmp_path)
    assert cm.default_roster() == refreshed


def test_main_dispatches_the_refreshed_roster_when_no_flag_is_given(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("COUNCIL_HOME", str(tmp_path))
    write_roster(tmp_path)
    prompt = tmp_path / "framed.txt"
    prompt.write_text("framed?")
    monkeypatch.setattr(cm, "load_key", lambda: "k")
    monkeypatch.setattr(cm, "_request", lambda *a: _body("an answer"))
    monkeypatch.setattr(sys, "argv", ["council_models.py", "--prompt-file", str(prompt)])
    cm.main()
    rows = json.loads(capsys.readouterr().out)
    assert [r["model_id"] for r in rows] == [s["model_id"] for s in ROSTER_JSON["seats"]]


# ---------------------------------------------------------------------------
# Output cap + useful HTTP errors (found live: flagship seats answered 402)
# ---------------------------------------------------------------------------
import io  # noqa: E402


class _FakeResponse:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def _capture_urlopen(monkeypatch, sent):
    def fake_urlopen(req, timeout):
        sent.append(json.loads(req.data.decode()))
        return _FakeResponse(_body("an answer"))
    monkeypatch.setattr(cm.urllib.request, "urlopen", fake_urlopen)


def test_request_caps_output_tokens(monkeypatch):
    """Uncapped, OpenRouter prices a call at the model's full output limit and refuses
    it (402) when the balance cannot cover that worst case."""
    sent = []
    _capture_urlopen(monkeypatch, sent)
    cm._request("openai/gpt-x", "q", "k", 5)
    assert sent[0]["max_tokens"] == cm.MAX_TOKENS > 0


def test_max_tokens_flag_sets_the_cap(monkeypatch, tmp_path, capsys):
    sent = []
    _capture_urlopen(monkeypatch, sent)
    monkeypatch.setattr(cm, "MAX_TOKENS", cm.MAX_TOKENS)   # main() sets it; restore afterwards
    _run_main(monkeypatch, tmp_path, capsys, "--seats", "1", "--max-tokens", "4000")
    assert [p["max_tokens"] for p in sent] == [4000]


def _api_error(code, message):
    body = json.dumps({"error": {"message": message, "code": code}}).encode()
    return urllib.error.HTTPError("https://openrouter.ai", code, "Payment Required", None, io.BytesIO(body))


def test_http_error_carries_the_api_message(monkeypatch):
    """'HTTP Error 402: Payment Required' hid the remedy the API had sent along."""
    def fake(*a):
        raise _api_error(402, "Add credits, or lower max_tokens or prompt size.")
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), "sk-or-test", 5))[0]
    assert r["ok"] is False and r["attempts"] == 1
    assert "402" in r["error"] and "Add credits, or lower max_tokens or prompt size." in r["error"]


def test_api_message_that_echoes_the_key_is_redacted(monkeypatch):
    def fake(*a):
        raise _api_error(401, "Invalid key sk-or-SECRET supplied")
    monkeypatch.setattr(cm, "_request", fake)
    r = asyncio.run(cm.run_council("q", _seats(1), "sk-or-SECRET", 5))[0]
    assert "sk-or-SECRET" not in r["error"] and "Invalid key" in r["error"]


IN_FLIGHT = "This request would exceed your available credits given your current in-flight requests."


def test_seat_refused_while_siblings_were_in_flight_gets_a_turn_alone(monkeypatch):
    """OpenRouter holds every in-flight call's worst-case cost against the balance, so on
    a small balance the dearest seat is refused only because its siblings are still
    running. Seen live: GPT-6.3 Astra refused in the batch, then answered when called alone."""
    seats = _seats(3)
    dearest = seats[0]["model_id"]
    calls = []

    def fake(model_id, *a):
        calls.append(model_id)
        if model_id == dearest and calls.count(dearest) == 1:
            raise _api_error(402, IN_FLIGHT)
        return _body("an answer")
    monkeypatch.setattr(cm, "_request", fake)

    results = asyncio.run(cm.run_council("q", seats, "sk-or-test", 5))

    assert [r["ok"] for r in results] == [True, True, True]
    assert results[0]["attempts"] == 2 and results[0]["error"] is None


def test_seat_still_refused_on_its_own_stays_failed_with_the_reason(monkeypatch):
    seats = _seats(3)
    broke = seats[0]["model_id"]

    def fake(model_id, *a):
        if model_id == broke:
            raise _api_error(402, "Add credits, or lower max_tokens or prompt size.")
        return _body("an answer")
    monkeypatch.setattr(cm, "_request", fake)

    results = asyncio.run(cm.run_council("q", seats, "sk-or-test", 5))

    assert [r["ok"] for r in results] == [False, True, True]
    assert results[0]["attempts"] == 2 and results[0]["http_status"] == 402
    assert "Add credits" in results[0]["error"]
