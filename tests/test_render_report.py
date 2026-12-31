"""Tests for render_report.py — fills report-template.html from a council bundle.

Pure-ish: build_report(bundle, ...) returns {html, transcript} strings so we can
assert structure without touching the filesystem.
"""
import sys
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skill" / "scripts"
TEMPLATE = (ROOT / "skill" / "report-template.html").read_text()
sys.path.insert(0, str(SCRIPTS))

import render_report as rr  # noqa: E402


def bundle():
    return {
        "framed": "CORE DECISION: test.\nBALLOT SPEC — A/B/C.",
        "tally": {"counts": {"A": 0, "B": 2, "C": 1, "ABSTAIN": 0}, "abstain": 0,
                  "total": 3, "confidence_by_stance": {"A": None, "B": 4.0, "C": 4.0}, "leader": "B"},
        "tallyStr": "A: 0 | B: 2 | C: 1 | ABSTAIN: 0. Leader: B.",
        "members": [
            {"label": "GPT 5.5 pro", "kind": "model", "stance": "C", "confidence": 4,
             "reason": "overload", "analysis": "**Hard truth.** Some *analysis*.\n\n- a\n- b"},
            {"label": "Lao Tzu", "kind": "figure", "stance": "B", "confidence": 3,
             "reason": "force nothing", "analysis": "Wu wei applies here."},
            {"label": "The Contrarian", "kind": "style", "stance": "B", "confidence": 4,
             "reason": "status quo failed", "analysis": "You avoid the real question."},
        ],
        "committees": [["GPT 5.5 pro", "Lao Tzu"], ["The Contrarian"]],
        "briefs": [
            {"committee": 0, "labels": ["GPT 5.5 pro", "Lao Tzu"], "miniTally": "1xC, 1xB",
             "text": "1. **Strongest case:** mixed.\n2. Split.\n3. Mini-tally: 1C 1B."},
            {"committee": 1, "labels": ["The Contrarian"], "miniTally": "1xB", "text": "Brief two."},
        ],
        "reviews": ["1. Strongest is Response A.\n2. Blind spot: marriage.\n3. All missed: the partner."],
        "verdict": ("## The Vote\nLeans B.\n\n## The Faction Map\n**Empiricists** back data.\n\n"
                    "## Where the Council Agrees\nDon't train a newborn.\n\n## Where the Council Clashes\n"
                    "A vs C.\n\n## Blind Spots the Council Caught\nThe partner.\n\n## The Recommendation\n"
                    "Do **B**.\n\n## The One Thing to Do First\nFix the routine tonight.\n\n## Kill Criteria\n"
                    "- If no change by month 4, escalate.\n\n## What the Council Doesn't Know\nIs there a co-parent?"),
        "factions": "**Empiricists**: trust trials.",
        "anonMap": {"A": 1, "B": 0},
        "convergence": 0.67,
    }


def render():
    return rr.build_report(bundle(), template=TEMPLATE, slug="test-senate",
                           date="2026-06-26", raw_title="Did we decide right?",
                           mode="Senate", tier="Tiered",
                           model_ids=["openai/gpt-5.5-pro"])


def test_no_unfilled_placeholders():
    out = render()
    assert "{{" not in out["html"] and "}}" not in out["html"]


def test_recommendation_and_hero_present():
    html = render()["html"]
    assert "Do <strong>B</strong>" in html         # markdown bold rendered
    assert "Fix the routine tonight" in html        # the one-thing hero


def test_every_member_and_review_rendered():
    html = render()["html"]
    for m in bundle()["members"]:
        assert m["label"] in html
    assert "Reviewer 1" in html


def test_committee_briefs_rendered():
    html = render()["html"]
    assert "Committee 1" in html and "Committee 2" in html


def test_vote_bar_present_for_senate():
    html = render()["html"]
    assert "The Vote" in html and "title=" in html   # at least one vote-bar segment


def test_transcript_has_verdict_and_ballots():
    out = render()
    assert "Chairman Verdict" in out["transcript"]
    assert "GPT 5.5 pro" in out["transcript"]
    assert "Load-bearing reason" in out["transcript"] or "reason" in out["transcript"].lower()


def test_anon_map_accepts_anonymize_string_values():
    """bundle.anonMap may be anonymize.py's map verbatim ({"Response A": "Committee 3"});
    string values must render as-is instead of crashing on `v + 1`."""
    b = bundle()
    b["anonMap"] = {"Response A": "Committee 2", "Response B": "Committee 1"}
    out = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                          raw_title="Q?", mode="Senate", tier="Tiered")
    assert "Response A=Committee 2" in out["html"]
    assert "Response B=Committee 1" in out["html"]


def test_injected_placeholder_survives():
    """A {{snake_case}} token inside advisor/verdict text must NOT be eaten by the cleanup pass."""
    b = bundle()
    b["verdict"] = b["verdict"].replace("Do **B**.", "Do **B** with the {{my_var}} token.")
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "{{my_var}}" in html


def test_leader_and_total_escaped():
    b = bundle()
    b["tally"]["leader"] = "<script>x</script>"
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html


def test_sec_no_substring_collision_on_disagrees():
    """The 'agrees' panel must not pick up a 'Where the Council Disagrees' section."""
    b = bundle()
    b["verdict"] = ("## Where the Council Disagrees\nDecoy disagreement.\n\n"
                    "## The Recommendation\nDo B.\n\n## The One Thing to Do First\nGo.")
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "Decoy disagreement." not in html


def test_run_stats_full_line_renders():
    b = bundle()
    b["runStats"] = {"seats": 36, "durationSec": 252, "tokens": 41203, "modelSpend": "$1.23"}
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "run-stats" in html
    assert "36 seats" in html
    assert "4m 12s" in html
    assert "41,203 tokens" in html
    assert "~$1.23 model spend" in html


def test_run_stats_partial_line_renders_only_given_parts():
    b = bundle()
    b["runStats"] = {"seats": 36, "duration": "4m 12s"}
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "run-stats" in html
    assert "36 seats" in html
    assert "4m 12s" in html
    assert "tokens" not in html
    assert "model spend" not in html


def test_no_run_stats_key_renders_no_stats_artifacts():
    b = bundle()
    assert "runStats" not in b
    html = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                           raw_title="Q?", mode="Senate", tier="Tiered")["html"]
    assert "run-stats" not in html


def test_degrades_without_senate_blocks():
    """A modes-1-4 bundle (no committees/briefs, 7-section verdict) still renders."""
    b = bundle()
    b["committees"] = []
    b["briefs"] = []
    b["verdict"] = "## The Recommendation\nDo B.\n\n## The One Thing to Do First\nStart now."
    out = rr.build_report(b, template=TEMPLATE, slug="x", date="2026-06-26",
                          raw_title="Q?", mode="Styles", tier="n/a")
    assert "{{" not in out["html"]
    assert "Do B" in out["html"]


# ───────── review fixes: the vote block follows the real tally ─────────

import json  # noqa: E402

import pytest  # noqa: E402


def _render(b, **kw):
    args = dict(template=TEMPLATE, slug="x", date="2026-06-26", raw_title="Q?", mode="Senate", tier="Tiered")
    args.update(kw)
    return rr.build_report(b, **args)


def _vote_card(html):
    start = html.index('class="vote-card"')
    return html[start:html.index("</ul>", start)]


def test_vote_block_renders_a_yes_no_ballot():
    b = bundle()
    b["tally"] = {"counts": {"YES": 30, "NO": 6}, "abstain": 2, "total": 38, "leader": "YES",
                  "confidence_by_stance": {}}
    html = _render(b)["html"]
    vote = _vote_card(html)
    assert '<span class="vote-key">YES</span>' in vote and '<span class="vote-tally">30' in vote
    assert '<span class="vote-key">NO</span>' in vote and '<span class="vote-tally">6' in vote
    assert '<span class="vote-key">ABSTAIN</span>' in vote and '<span class="vote-tally">2' in vote
    assert "Gentle foundations" not in html and "Hold course" not in html


def test_explicit_and_unparseable_abstentions_are_summed():
    b = bundle()
    b["tally"]["counts"]["ABSTAIN"] = 1   # older bundles counted explicit abstentions here
    b["tally"]["abstain"] = 2             # tally_ballots.py reports them here
    vote = _vote_card(_render(b)["html"])
    assert vote.count('<span class="vote-key">ABSTAIN</span>') == 1
    assert '<span class="vote-tally">3' in vote


def test_stance_labels_are_escaped():
    b = bundle()
    b["stanceLabels"] = {"B": "Stay<img src=x onerror=alert(1)>"}
    html = _render(b)["html"]
    assert "<img src=x" not in html
    assert "Stay&lt;img" in html


def test_slug_and_mode_are_escaped():
    html = _render(bundle(), slug='x"><img src=x onerror=alert(1)>',
                   mode="Senate<script>alert(1)</script>")["html"]
    assert "<img src=x" not in html
    assert "<script>alert(1)" not in html


# ───────── non-voting modes carry no vote furniture ─────────

def _styles_bundle():
    verdict = "## Where the Council Agrees" + bundle()["verdict"].split("## Where the Council Agrees", 1)[1]
    return {"framed": "CORE DECISION: test.",
            "members": [{"label": "The Contrarian", "kind": "style", "content": "Hard truth."},
                        {"label": "The Executor", "kind": "style", "content": "Ship the small version."}],
            "reviews": [], "verdict": verdict}


def _render_styles(**kw):
    args = dict(template=TEMPLATE, slug="x", date="2026-06-26", raw_title="Q?", mode="Styles", tier="Express")
    args.update(kw)
    return rr.build_report(_styles_bundle(), **args)


def test_non_voting_run_has_no_vote_furniture():
    out = _render_styles()
    html, transcript = out["html"], out["transcript"]
    assert "Vote A" not in html and "Top-option share" not in html and "Leading option" not in html
    assert 'class="stance' not in html
    assert "## The Vote" not in transcript and "### Ballots" not in transcript
    assert "Option None" not in transcript and "_Reason: —_" not in transcript
    assert "Hard truth." in html and "Ship the small version." in transcript


def test_simulated_tier_is_disclosed_in_the_html():
    html = _render_styles(mode="Models", tier="SIMULATED")["html"]
    assert 'class="mode-banner simulated"' in html
    assert "SIMULATED" in html


def test_null_anon_map_renders():
    b = bundle()
    b["anonMap"] = None      # express mode skips anonymization
    assert "The Recommendation" in _render(b)["html"]


# ───────── verdict parsing ─────────

def test_subheading_stays_inside_its_section():
    b = bundle()
    b["verdict"] = b["verdict"].replace("## The Recommendation\nDo **B**.",
                                        "## The Recommendation\n### Short answer\nDo **B**.")
    html = _render(b)["html"]
    assert "Do <strong>B</strong>" in html   # the panel used to come out empty
    assert "###" not in html


def test_numbered_list_with_blank_lines_is_one_list():
    out = rr.md_block("1. one\n\n2. two\n\n3. three")
    assert out.count("<ol>") == 1 and out.count("<li>") == 3


# ───────── CLI guards ─────────

def _run_cli(monkeypatch, tmp_path, b, *extra):
    bf = tmp_path / "bundle.json"
    bf.write_text(json.dumps(b))
    out_dir = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["render_report.py", "--bundle-file", str(bf), "--raw-title", "Q?",
                                      "--out-dir", str(out_dir), *extra])
    rr.main()
    return out_dir


def test_cli_requires_mode_for_a_bundle_without_committees(monkeypatch, tmp_path):
    """Defaulting to Senate would label a Styles run a Senate in the banner and the index."""
    with pytest.raises(SystemExit) as e:
        _run_cli(monkeypatch, tmp_path, _styles_bundle(), "--slug", "x")
    assert e.value.code not in (0, None)
    assert not list(tmp_path.rglob("council-*"))


def test_cli_defaults_to_senate_when_the_bundle_has_committees(monkeypatch, tmp_path):
    out_dir = _run_cli(monkeypatch, tmp_path, bundle(), "--slug", "x")
    assert len(list(out_dir.glob("council-*"))) == 2


def test_cli_rejects_a_slug_that_escapes_the_out_dir(monkeypatch, tmp_path):
    with pytest.raises(SystemExit) as e:
        _run_cli(monkeypatch, tmp_path, bundle(), "--slug", "x/../../escaped")
    assert e.value.code not in (0, None)
    assert not list(tmp_path.rglob("*escaped*"))


def test_cli_fails_loudly_when_the_verdict_has_no_recommendation(monkeypatch, tmp_path):
    b = bundle()
    b["verdict"] = b["verdict"].replace("## ", "**").replace("\n\n**", "**\n\n**")   # bold headers, not ##
    with pytest.raises(SystemExit) as e:
        _run_cli(monkeypatch, tmp_path, b, "--slug", "x")
    assert e.value.code not in (0, None)
    assert not list(tmp_path.rglob("council-*"))


def test_cli_takes_the_title_from_the_bundle(monkeypatch, tmp_path):
    """A question on the command line is shell-interpolated: "$97 vs $497" arrives as "7 vs 97"."""
    b = bundle()
    b["rawTitle"] = "Should I price at $97 or $497?"
    bf = tmp_path / "bundle.json"
    bf.write_text(json.dumps(b))
    monkeypatch.setattr(sys, "argv", ["render_report.py", "--bundle-file", str(bf), "--slug", "x",
                                      "--out-dir", str(tmp_path / "out")])
    rr.main()
    html = next((tmp_path / "out").glob("council-*.html")).read_text()
    assert "Should I price at $97 or $497?" in html


def test_cli_needs_a_title_from_somewhere(monkeypatch, tmp_path):
    bf = tmp_path / "bundle.json"
    bf.write_text(json.dumps(bundle()))
    monkeypatch.setattr(sys, "argv", ["render_report.py", "--bundle-file", str(bf), "--slug", "x",
                                      "--out-dir", str(tmp_path / "out")])
    with pytest.raises(SystemExit) as e:
        rr.main()
    assert e.value.code not in (0, None)
