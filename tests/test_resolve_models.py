"""Tests for resolve_models.py — pure logic + mocked catalog (no network)."""
import sys
import pathlib

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "skill" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import resolve_models as rm  # noqa: E402

# Synthetic OpenRouter catalog: newer 'created' should win; variants excluded.
CATALOG = [
    {"id": "openai/gpt-5.0", "created": 100},
    {"id": "openai/gpt-5.1", "created": 200},                 # newest flagship -> win
    {"id": "openai/gpt-5.1-mini", "created": 300},            # excluded (mini)
    {"id": "google/gemini-3-pro", "created": 150},            # win
    {"id": "google/gemini-2.5-pro", "created": 140},          # fallback if newest is unservable
    {"id": "google/gemini-2.5-flash-lite", "created": 400},   # excluded (flash-lite)
    {"id": "x-ai/grok-4", "created": 120},                    # win
    {"id": "anthropic/claude-sonnet-4.6", "created": 210},    # win
    {"id": "anthropic/claude-3-haiku", "created": 50},
    {"id": "deepseek/deepseek-v4", "created": 180},           # breadth win
    {"id": "mistralai/mistral-large", "created": 90},
]

ALL_OK = lambda mid: True  # offline validator that approves everything


def test_excludes_variants_and_picks_newest():
    # no validator -> pick newest non-variant (offline)
    picks = rm.pick_latest_per_vendor(CATALOG, rm.CORE_VENDORS)
    assert picks["openai"]["model_id"] == "openai/gpt-5.1"      # not the mini, not 5.0
    assert picks["google"]["model_id"] == "google/gemini-3-pro" # not the flash-lite
    assert picks["x-ai"]["model_id"] == "x-ai/grok-4"
    assert picks["anthropic"]["model_id"] == "anthropic/claude-sonnet-4.6"


def test_validator_falls_through_to_next_servable():
    # reject the newest openai flagship -> resolver must fall through to the next-newest
    reject_51 = lambda mid: mid != "openai/gpt-5.1"
    picks = rm.pick_latest_per_vendor(CATALOG, ["openai"], validate=reject_51)
    assert picks["openai"]["model_id"] == "openai/gpt-5.0"      # fell through, skipped the mini

    # reject everything for a vendor -> that vendor is dropped, no crash
    picks = rm.pick_latest_per_vendor(CATALOG, ["openai"], validate=lambda mid: False)
    assert "openai" not in picks


def test_resolve_builds_four_core_plus_one_breadth(monkeypatch):
    monkeypatch.setattr(rm, "fetch_models", lambda: CATALOG)
    data = rm.resolve("2026-06-25", validate=ALL_OK)
    vendors = [s["vendor"] for s in data["seats"]]
    assert vendors[:4] == ["openai", "google", "x-ai", "anthropic"]
    assert len(data["seats"]) == 5  # 4 core + 1 breadth
    assert data["seats"][4]["vendor"] in rm.BREADTH_VENDORS
    assert data["chair"] == {"label": "Claude Opus", "native": True}
    assert data["resolved_at"] == "2026-06-25"


def test_resolve_drops_unservable_and_uses_next(monkeypatch):
    monkeypatch.setattr(rm, "fetch_models", lambda: CATALOG)
    # gemini-3-pro is "unservable" (simulating a 404) -> google seat must fall through
    bad = {"google/gemini-3-pro"}
    data = rm.resolve("2026-06-25", validate=lambda mid: mid not in bad)
    google = next(s for s in data["seats"] if s["vendor"] == "google")
    assert google["model_id"] != "google/gemini-3-pro"


def test_render_roster_has_parseable_json_block(monkeypatch):
    monkeypatch.setattr(rm, "fetch_models", lambda: CATALOG)
    data = rm.resolve("2026-06-25", validate=ALL_OK)
    md = rm.render_roster(data)
    import re, json
    m = re.search(r"```json\s*(\{.*?\})\s*```", md, re.S)
    assert m, "render_roster must emit a ```json block"
    parsed = json.loads(m.group(1))
    assert len(parsed["seats"]) == 5


def test_pretty_label():
    assert rm._pretty_label("openai", "openai/gpt-5.1") == "GPT 5.1"
    assert rm._pretty_label("anthropic", "anthropic/claude-sonnet-4.6").startswith("Claude")


# ---------------------------------------------------------------------------
# "Latest and greatest": top price tier of the lab's current wave, newest first
# ---------------------------------------------------------------------------
import datetime  # noqa: E402
import json  # noqa: E402

import pytest  # noqa: E402

DAY = 86400
NOW = 1_800_000_000


def _m(model_id, days_ago, usd_in=0.0, usd_out=0.0):
    """A catalog row: released `days_ago`, priced in USD per million tokens."""
    return {"id": model_id, "created": NOW - days_ago * DAY,
            "pricing": {"prompt": str(usd_in / 1e6), "completion": str(usd_out / 1e6)}}


def _pick(catalog, vendor, validate=None):
    return rm.pick_latest_per_vendor(catalog, [vendor], validate)[vendor]["model_id"]


def test_top_tier_beats_a_newer_cheaper_release():
    """A mid-tier model shipped last week must not unseat the lab's flagship."""
    catalog = [
        _m("anthropic/claude-opus-5.6", 9, 4, 20),
        _m("anthropic/claude-sonnet-5.6", 9, 2, 10),
        _m("anthropic/claude-haiku-5.5", 84, 0.1, 0.5),
        _m("anthropic/claude-fable-5.2", 51, 8, 40),
    ]
    assert _pick(catalog, "anthropic") == "anthropic/claude-fable-5.2"


def test_newest_wins_inside_the_top_tier():
    """A successor priced a little under its predecessor still supersedes it."""
    catalog = [
        _m("anthropic/claude-fable-5.1", 62, 10, 50),
        _m("anthropic/claude-fable-5.2", 51, 8, 40),
    ]
    assert _pick(catalog, "anthropic") == "anthropic/claude-fable-5.2"


def test_expensive_model_from_an_older_wave_is_ignored():
    """Last spring's $180/M model must not define the tier once the lab has moved on."""
    catalog = [
        _m("openai/gpt-6.3-astra", 19, 8, 40),
        _m("openai/gpt-6.2-sol", 43, 2, 10),
        _m("openai/gpt-5.5-pro", 250, 30, 180),
    ]
    assert _pick(catalog, "openai") == "openai/gpt-6.3-astra"


@pytest.mark.parametrize("variant", [
    "openai/gpt-6.2-cyber",         # access-restricted security model
    "openai/gpt-6.3-astra:batch",   # serving variant of the same model
    "openai/gpt-6.3-astra-fast",    # speed tier of the same model
])
def test_restricted_and_serving_variants_are_never_seats(variant):
    catalog = [_m(variant, 2, 40, 200), _m("openai/gpt-6.3-astra", 19, 8, 40)]
    assert _pick(catalog, "openai") == "openai/gpt-6.3-astra"


def test_vision_model_is_not_the_mistral_seat():
    catalog = [_m("mistralai/pixtral-large-2502", 41, 2, 6),
               _m("mistralai/mistral-large-4-0", 85, 0.7, 2.1)]
    assert _pick(catalog, "mistralai") == "mistralai/mistral-large-4-0"


def test_unservable_top_tier_falls_to_the_next_tier_of_the_same_wave():
    """If the flagship will not answer this key, take the next tier down, not an old model."""
    catalog = [
        _m("anthropic/claude-opus-5.6", 9, 4, 20),
        _m("anthropic/claude-mythos-5.2", 52, 8, 40),
        _m("anthropic/claude-opus-4.1", 400, 15, 75),
    ]
    blocked = {"anthropic/claude-mythos-5.2"}
    assert _pick(catalog, "anthropic", lambda mid: mid not in blocked) == "anthropic/claude-opus-5.6"


def test_older_wave_is_the_last_resort():
    catalog = [_m("anthropic/claude-opus-5.6", 9, 4, 20), _m("anthropic/claude-opus-4.1", 400, 15, 75)]
    assert _pick(catalog, "anthropic", lambda mid: "5.6" not in mid) == "anthropic/claude-opus-4.1"


def test_seat_records_release_date_and_price():
    """An auto-incrementing roster must show what it picked and what it costs."""
    seat = rm.pick_latest_per_vendor([_m("x-ai/grok-4.7", 100, 2, 6)], ["x-ai"])["x-ai"]
    assert seat["released"] == datetime.date.fromtimestamp(NOW - 100 * DAY).isoformat()
    assert seat["usd_per_m"] == [2.0, 6.0]


# ---------------------------------------------------------------------------
# CLI: --write must never destroy a good roster, and dates itself
# ---------------------------------------------------------------------------
def _run_resolver(monkeypatch, capsys, *argv, servable=True):
    monkeypatch.setattr(rm, "fetch_models", lambda: CATALOG)
    monkeypatch.setattr(rm, "load_key", lambda: "k")
    monkeypatch.setattr(rm, "_probe_chat", lambda mid, key, timeout=25: servable)
    monkeypatch.setattr(sys, "argv", ["resolve_models.py", *argv])
    rm.main()
    return json.loads(capsys.readouterr().out)


def test_date_defaults_to_today(monkeypatch, capsys):
    """`unknown` silently switched off the staleness warning."""
    data = _run_resolver(monkeypatch, capsys)
    assert data["resolved_at"] == datetime.date.today().isoformat()


def test_write_refuses_to_replace_a_roster_when_too_few_seats_resolve(monkeypatch, capsys, tmp_path):
    roster = tmp_path / "roster.md"
    roster.write_text("GOOD ROSTER")
    with pytest.raises(SystemExit) as e:
        _run_resolver(monkeypatch, capsys, "--write", "--out", str(roster), servable=False)
    assert e.value.code not in (0, None)
    assert roster.read_text() == "GOOD ROSTER"


def test_write_goes_to_the_council_home_not_the_checkout(monkeypatch, capsys, tmp_path):
    """A refresh must not dirty the git checkout the skill is installed from."""
    monkeypatch.setenv("COUNCIL_HOME", str(tmp_path / "home"))
    bundled_before = rm.BUNDLED_ROSTER.read_text()
    _run_resolver(monkeypatch, capsys, "--write")
    written = tmp_path / "home" / "roster.md"
    assert written.is_file() and "```json" in written.read_text()
    assert rm.BUNDLED_ROSTER.read_text() == bundled_before


def test_rejects_a_date_that_is_not_iso(monkeypatch, capsys):
    """A free-text date lands in the roster and breaks the staleness maths downstream."""
    with pytest.raises(SystemExit) as e:
        _run_resolver(monkeypatch, capsys, "--date", "unknown")
    assert e.value.code not in (0, None)


def test_seat_label_is_the_catalog_name_without_the_lab_prefix():
    row = dict(_m("anthropic/claude-fable-5.2", 51, 8, 40), name="Anthropic: Claude Fable 5.2")
    assert rm.pick_latest_per_vendor([row], ["anthropic"])["anthropic"]["label"] == "Claude Fable 5.2"
