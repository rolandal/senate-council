#!/usr/bin/env python3
"""Render a council bundle into the HTML report + markdown transcript.

Fills `report-template.html` from a single bundle dict so the orchestrator never
has to hand-template the output (and every report comes out visually identical).
Built for the Senate (vote bar, faction map, committee briefs) and degrades
cleanly for modes 1-4 (no committees -> Senate-only blocks render empty).

The one hard contract it relies on: the chairman verdict uses `## ` section
headers (The Vote / The Faction Map / Where the Council Agrees / ... / What the
Council Doesn't Know). A dumb substring splitter maps them to placeholders, so
keep that header format rigid.

Bundle schema (keys optional unless noted):
  framed (str, required) · tally {counts, total, confidence_by_stance, leader}
  tallyStr (str) · members [{label, kind, stance, confidence, reason, analysis?}]
    — OR the pipeline shape [{label, kind, content}] (same objects fed to
    tally_ballots/anonymize/check_quorum): the renderer parses the trailing
    BALLOT line out of `content` into stance/confidence/reason/analysis itself.
  committees [[label,...]] · briefs [{committee, labels, miniTally, text}]
    — OR [{label: "Committee N", text|content}]: index, member labels, and
    miniTally are derived from the label digits + committees + member ballots.
  reviews [str] — OR [{label, content}] · verdict (str, required) · factions (str)
  anonMap — {letter: committee idx} ints (rendered "A=Committee <idx+1>") OR the
  `map` returned by anonymize.py verbatim ({"Response A": "Committee 3"}, string
  values rendered as-is)
  convergence (float) · stanceLabels {letter: label} (overrides default A/B/C names)

  rawTitle (str) — the user's question for the report H1 (or pass --raw-title)

  python3 render_report.py --bundle-file b.json --slug pricing-senate \
      --mode Senate [--out-dir ~/council-log] [--date YYYY-MM-DD] \
      [--tier Tiered] [--native-model "Sonnet 4.6"] \
      [--model-ids "openai/...,google/...,..."]

--mode is required unless the bundle has committees (then it defaults to Senate).
--slug may only contain letters, digits, '.', '_' and '-'.
"""
import argparse
import datetime
import html
import json
import os
import re
from pathlib import Path

KIND_ORDER = {"model": 0, "style": 1, "figure": 2}
# (display label, css-slug) — colors live in the template stylesheet, not inline
KIND_BADGE = {"figure": ("Figure", "figure"), "style": ("Lens", "lens"), "model": ("Model", "model")}
# Only ABSTAIN has a universal label. What A/B/C (or YES/NO, or anything else) mean
# is defined by each question's ballot options: pass them via bundle["stanceLabels"]
# (e.g. {"A": "Relocate", "B": "Stay put"}). A stance with no label shows its key.
STANCE_LBL = {"ABSTAIN": "Abstain"}
# Colour slots defined in the template stylesheet. Stances take them in display
# order; a fourth stance onward, and abstentions, use the neutral slot.
_SLOTS = ("A", "B", "C")
_NEUTRAL_SLOT = "ABSTAIN"

# Only OUR template placeholders get cleared if left unfilled — never a stray
# {{snake_case}} that legitimately appears inside advisor/verdict text.
_KNOWN_PLACEHOLDER = re.compile(
    r"\{\{(?:slug|mode|timestamp|question_raw|question_framed|mode_banner|diversity_scorecard|"
    r"senate_vote|senate_factions|verdict_one_thing|verdict_recommendation|verdict_agrees|"
    r"verdict_clashes|verdict_blindspots|verdict_kill_criteria|verdict_unknowns|committee_briefs|"
    r"advisor_cards|review_cards|anonymization_map|advisor_pack)\}\}")


# ───────────────────────── tiny markdown -> html ─────────────────────────
def md_inline(t):
    t = html.escape(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    return t


_BULLET = r"^\s*[-*]\s+(.*)"
_NUMBERED = r"^\s*\d+[.)]\s+(.*)"
_HEADING = r"^\s*#{1,6}\s+(\S.*)"


def _take_list(lines, i, pat):
    """Collect list items matching `pat` from line i, allowing blank lines between
    them (models often write "1. …", blank line, "2. …"). Returns (items, next_i)."""
    items = []
    while i < len(lines):
        m = re.match(pat, lines[i])
        if m:
            items.append(md_inline(m.group(1)))
            i += 1
            continue
        j = i
        while j < len(lines) and not lines[j].strip():
            j += 1
        if i < j < len(lines) and re.match(pat, lines[j]):
            i = j
            continue
        break
    return items, i


def md_block(text):
    """Convert a markdown block (paragraphs, sub-headings, -, 1. lists) to html."""
    if not text:
        return ""
    lines = text.strip().split("\n")
    out, i = [], 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            i += 1
            continue
        heading = re.match(_HEADING, ln)
        if heading:
            out.append("<p><strong>" + md_inline(heading.group(1)) + "</strong></p>")
            i += 1
        elif re.match(_BULLET, ln):
            items, i = _take_list(lines, i, _BULLET)
            out.append("<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>")
        elif re.match(_NUMBERED, ln):
            items, i = _take_list(lines, i, _NUMBERED)
            out.append("<ol>" + "".join(f"<li>{x}</li>" for x in items) + "</ol>")
        else:
            para = [ln]
            i += 1
            while (i < len(lines) and lines[i].strip()
                   and not any(re.match(p, lines[i]) for p in (_BULLET, _NUMBERED, _HEADING))):
                para.append(lines[i].rstrip())
                i += 1
            out.append("<p>" + md_inline(" ".join(para)) + "</p>")
    return "\n".join(out)


def split_sections(v):
    """Split a `## header` verdict into {lowercased-header: body}. A `###` line is
    a sub-heading inside its section, not a new section."""
    secs, cur, buf = {}, None, []
    for ln in (v or "").split("\n"):
        h = re.match(r"^\s*#{1,2}\s+(.*)", ln)
        if h:
            if cur is not None:
                secs[cur] = "\n".join(buf).strip()
            cur = h.group(1).strip().lower().replace("’", "'")
            buf = []
        else:
            buf.append(ln)
    if cur is not None:
        secs[cur] = "\n".join(buf).strip()
    return secs


def _sec(secs, *keys, default=""):
    # exact header match first (avoids "agree" matching "disagrees"), then substring
    for k in keys:
        if k in secs:
            return secs[k]
    for k in keys:
        for have in secs:
            if k in have:
                return secs[have]
    return default


def _sorted_members(members):
    return sorted(members, key=lambda m: (KIND_ORDER.get(m.get("kind"), 9), m.get("label", "")))


# ───────────────────────── pipeline-shape normalization ─────────────────────────
# The rest of the pipeline (tally_ballots, anonymize, check_quorum) exchanges seats
# as {label, kind, content}. Accept that shape here too: parse the BALLOT line out
# of raw content instead of silently rendering "Ballot only" placeholder cards.
_BALLOT_RE = re.compile(
    r"BALLOT:\s*stance\s*=\s*(?P<stance>[^|]+?)\s*\|\s*confidence\s*=\s*(?P<conf>[^|]+?)"
    r"\s*\|\s*reason\s*=\s*(?P<reason>.+)", re.I)


def _canon_stance(raw):
    s = (raw or "").strip().strip("*").strip()
    if not s:
        return "?"
    if s.upper().startswith("ABSTAIN"):
        return "ABSTAIN"
    m = re.search(r"\boption\s+([A-Za-z])\b", s, re.I) or re.fullmatch(r"([A-Za-z])", s)
    return m.group(1).upper() if m else s


def _normalize_member(m):
    """Fill analysis/stance/confidence/reason from raw `content` when absent."""
    if m.get("analysis") or not m.get("content"):
        return m
    out = dict(m)
    lines = out["content"].strip().splitlines()
    ballot_idx = next((i for i in range(len(lines) - 1, -1, -1)
                       if "BALLOT:" in lines[i].upper()), None)
    if ballot_idx is not None:
        bm = _BALLOT_RE.search(lines[ballot_idx].strip().strip("*"))
        if bm:
            out.setdefault("stance", _canon_stance(bm.group("stance")))
            conf = bm.group("conf").strip()
            out.setdefault("confidence", int(conf) if conf.isdigit() else conf)
            out.setdefault("reason", bm.group("reason").strip().strip("*").strip())
        analysis = "\n".join(lines[:ballot_idx]).strip()
    else:
        analysis = "\n".join(lines).strip()
    if analysis:
        out["analysis"] = analysis
    return out


def _normalize_brief(b, committees, members):
    """Accept {label: 'Committee N', text|content} briefs; derive index/labels/miniTally."""
    out = dict(b)
    if not out.get("text") and out.get("content"):
        out["text"] = out["content"]
    if "committee" not in out:
        dm = re.search(r"(\d+)", str(out.get("label", "")))
        if dm:
            out["committee"] = int(dm.group(1)) - 1
    idx = out.get("committee")
    if not out.get("labels") and isinstance(idx, int) and 0 <= idx < len(committees):
        out["labels"] = committees[idx]
    if not out.get("miniTally") and out.get("labels"):
        by_label = {m.get("label"): m.get("stance") for m in members}
        counts = {}
        for lab in out["labels"]:
            st = by_label.get(lab)
            if st:
                counts[st] = counts.get(st, 0) + 1
        if counts:
            out["miniTally"] = " · ".join(f"{v} {k}" for k, v in
                                          sorted(counts.items(), key=lambda kv: -kv[1]))
    return out


def _normalize_review(r):
    if isinstance(r, str):
        return r
    label = r.get("label") or "Reviewer"
    body = r.get("content") or r.get("text") or ""
    return f"{label}\n{body}"


# ───────────────────────── block builders ─────────────────────────
def _vote_rows(tally):
    """([(stance, count)] in display order, abstentions).

    Stances come from the tally itself, so a YES/NO or open ballot renders as what
    it was. Abstentions are the unparseable ballots (`tally["abstain"]`) plus any
    explicit ones an older bundle counted under counts["ABSTAIN"].
    """
    counts = (tally or {}).get("counts") or {}
    stances = sorted((k for k in counts if str(k).upper() != "ABSTAIN"), key=lambda k: str(k).casefold())
    abstain = int((tally or {}).get("abstain") or 0)
    abstain += sum(int(n or 0) for k, n in counts.items() if str(k).upper() == "ABSTAIN")
    return [(k, int(counts[k] or 0)) for k in stances], abstain


def _slot(stance, stances):
    """CSS colour slot for a stance (see _SLOTS)."""
    i = stances.index(stance) if stance in stances else len(_SLOTS)
    return _SLOTS[i] if i < len(_SLOTS) else _NEUTRAL_SLOT


def _vote_block(tally, vote_prose="", stance_lbl=STANCE_LBL):
    if not tally or not tally.get("total"):
        return ""
    rows, abstain = _vote_rows(tally)
    stances = [k for k, _ in rows]
    cb = tally.get("confidence_by_stance", {})
    shown = [(k, n, _slot(k, stances)) for k, n in rows] + [("ABSTAIN", abstain, _NEUTRAL_SLOT)]
    seg = "".join(
        f'<span class="vote-seg vote--{slot}" style="flex:{n}" title="{html.escape(str(k))}: {n}"></span>'
        for k, n, slot in shown if n)
    legend = []
    for k, n, slot in shown:
        conf = f'<span class="conf">conf {html.escape(str(cb.get(k)))}</span>' if cb.get(k) else ""
        legend.append(
            f'<li><span class="vote-dot vote--{slot}"></span>'
            f'<span class="vote-key">{html.escape(str(k))}</span>'
            f'<span class="vote-lbl">{html.escape(str(stance_lbl.get(k, "")))}</span>'
            f'<span class="vote-tally">{n}{conf}</span></li>')
    lead = tally.get("leader")
    lead = html.escape("/".join(lead) if isinstance(lead, list) else str(lead))
    total = html.escape(str(tally["total"]))
    return (f'<div class="vote-card">'
            f'<div class="vote-head"><h3>The Vote</h3>'
            f'<span class="vote-meta">{total} seats &middot; leader {lead}</span></div>'
            f'<div class="vote-bar">{seg}</div>'
            f'<ul class="vote-legend">{"".join(legend)}</ul>'
            f'{md_block(vote_prose)}</div>')


def _faction_block(factionmap_txt, factions_raw):
    body = factionmap_txt or factions_raw
    if not body:
        return ""
    return (f'<h2>The Faction Map</h2>\n'
            f'<div class="verdict-section verdict-section--factions">{md_block(body)}</div>')


def _brief_cards(briefs):
    if not briefs:
        return ""
    cards = []
    for b in briefs:
        labs = html.escape(", ".join(b.get("labels", [])))
        name = b.get("label") or f'Committee {b.get("committee", 0) + 1}'
        cards.append(
            f'<details class="advisor-card"><summary>'
            f'<span class="advisor-name">{html.escape(name)}</span>'
            f'<span class="advisor-headline">{html.escape(b.get("miniTally", ""))} &middot; {labs}</span>'
            f'</summary><div class="advisor-body">{md_block(b.get("text", ""))}</div></details>')
    return '<h2>Committee Briefs</h2><div class="advisor-grid">' + "\n".join(cards) + "</div>"


def _advisor_cards(members, stance_lbl=STANCE_LBL, stances=()):
    stances = list(stances)
    cards = []
    for m in _sorted_members(members):
        knd, slug = KIND_BADGE.get(m.get("kind"), ("?", "x"))
        if m.get("analysis"):
            body = md_block(m["analysis"])
        else:
            body = (f'<p><em>Ballot only.</em> Load-bearing reason: '
                    f'{html.escape(m.get("reason") or "—")}</p>')
        stance = m.get("stance")
        chip = ""
        if stance:                       # modes 1-4 have no ballot, so no chip
            conf = m.get("confidence")
            conf_html = f"<small>{html.escape(str(conf))}</small>" if conf else ""
            title = str(stance_lbl.get(stance) or stance) + (f", confidence {conf}" if conf else "")
            slot = _NEUTRAL_SLOT if str(stance).upper() == "ABSTAIN" else _slot(stance, stances)
            chip = (f'<span class="stance stance--{slot}" title="{html.escape(title)}">'
                    f'{html.escape(str(stance))}{conf_html}</span>')
        headline = html.escape((m.get("reason") or "").strip())
        cards.append(
            f'<details class="advisor-card"><summary>'
            f'<span class="kind kind--{slug}">{knd}</span>'
            f'<span class="advisor-name">{html.escape(m.get("label", "?"))}</span>'
            f'{chip}'
            f'<span class="advisor-headline">{headline}</span>'
            f'</summary><div class="advisor-body">{body}</div></details>')
    return "\n".join(cards)


def _review_cards(reviews):
    out = []
    for i, r in enumerate(reviews or []):
        first = html.escape((r.strip().split("\n")[0])[:90])
        out.append(
            f'<details class="review-card"><summary><span class="advisor-name">Reviewer {i + 1}</span>'
            f'<span class="advisor-headline">{first}…</span></summary>'
            f'<div class="review-body">{md_block(r)}</div></details>')
    return "\n".join(out)


def _scorecard(members, tally, conv):
    nf = sum(1 for m in members if m.get("kind") == "figure")
    ns = sum(1 for m in members if m.get("kind") == "style")
    nm = sum(1 for m in members if m.get("kind") == "model")
    kinds = (f'<div class="metric"><div class="v">{nf}·{ns}·{nm}</div>'
             f'<div class="k">Figures · Lenses · Models</div></div>')
    if not (tally or {}).get("total"):   # modes 1-4: nobody voted, so no vote metrics
        return ('<div class="scorecard">'
                f'<div class="metric"><div class="v">{len(members)}</div><div class="k">Seats</div></div>'
                f'{kinds}</div>')
    rows = _vote_rows(tally)[0][:len(_SLOTS)]
    votes = "·".join(str(n) for _, n in rows)
    keys = " · ".join(html.escape(str(k)) for k, _ in rows)
    lead = tally.get("leader")
    lead = html.escape("/".join(lead) if isinstance(lead, list) else str(lead or "—"))
    total = html.escape(str(tally["total"]))
    return (
        '<div class="scorecard">'
        f'<div class="metric"><div class="v">{total}</div><div class="k">Seats voting</div></div>'
        f'{kinds}'
        f'<div class="metric"><div class="v">{votes}</div><div class="k">Vote {keys}</div></div>'
        f'<div class="metric"><div class="v">{lead}</div><div class="k">Leading option</div></div>'
        f'<div class="metric"><div class="v">{int(round((conv or 0) * 100))}%</div><div class="k">Top-option share</div></div>'
        '</div>')


def _fmt_duration(sec):
    """Format a number of seconds as 'Xm Ys'; empty string if not numeric."""
    try:
        sec = int(round(float(sec)))
    except (TypeError, ValueError):
        return ""
    m, s = divmod(max(sec, 0), 60)
    return f"{m}m {s}s"


def run_stats_line(run_stats, *, escape_html=True):
    """Build the compact 'N seats · Xm Ys · N,NNN tokens · ~$X.XX model spend' line.

    Every part is optional and only included if provided; returns '' if the
    dict is empty/None/has no usable parts (renderer must then add nothing).
    escape_html=True (HTML output) escapes string values and joins with the
    `&middot;` entity; escape_html=False (plain-text transcript) joins with a
    literal middot and leaves strings unescaped.
    """
    if not run_stats:
        return ""
    esc = html.escape if escape_html else str
    parts = []
    if run_stats.get("seats") is not None:
        parts.append(f'{esc(str(run_stats["seats"]))} seats')
    duration = run_stats.get("duration")
    if duration:
        parts.append(esc(str(duration)))
    elif run_stats.get("durationSec") is not None:
        d = _fmt_duration(run_stats["durationSec"])
        if d:
            parts.append(d)
    if run_stats.get("tokens") is not None:
        try:
            parts.append(f'{int(run_stats["tokens"]):,} tokens')
        except (TypeError, ValueError):
            pass
    if run_stats.get("modelSpend"):
        parts.append(f'~{esc(str(run_stats["modelSpend"]))} model spend')
    return (" &middot; " if escape_html else " · ").join(parts)


def _banner(mode, tier, members, native_model, model_ids, run_stats=None):
    nf = sum(1 for m in members if m.get("kind") == "figure")
    ns = sum(1 for m in members if m.get("kind") == "style")
    nm = sum(1 for m in members if m.get("kind") == "model")
    ids = model_ids or [m["label"] for m in members if m.get("kind") == "model"]
    ids_code = f'<code>{html.escape(" · ".join(ids))}</code>' if ids else ""
    stats = run_stats_line(run_stats)
    stats_html = f'<span class="run-stats">{stats}</span>' if stats else ""
    sim = " simulated" if "simulat" in tier.lower() else ""   # mode honesty: never hide a simulated run
    if mode.lower() == "senate":
        return (f'<div class="mode-banner{sim}"><strong>SENATE &middot; {html.escape(tier)}</strong>'
                f'<span>{len(members)} seats: {nf} figures + {ns} lenses '
                f'(native, {html.escape(native_model)}) + {nm} real model seats</span>'
                f'{ids_code}'
                f'<span>Clerk / Whips / Reviewers / Chairman on Opus, max effort</span>'
                f'{stats_html}</div>')
    tier_html = f" &middot; {html.escape(tier)}" if tier.lower() not in ("", "tiered", "n/a") else ""
    return (f'<div class="mode-banner{sim}"><strong>{html.escape(mode)}{tier_html}</strong>'
            f'<span>{len(members)} advisors</span>{ids_code}{stats_html}</div>')


# ───────────────────────── public API ─────────────────────────
def build_report(bundle, *, template, slug, date, raw_title,
                 mode="Senate", tier="Tiered", native_model="Sonnet 4.6", model_ids=None,
                 timestamp=None):
    """Return {'html': ..., 'transcript': ...} for the given bundle."""
    members = [_normalize_member(m) for m in bundle.get("members", [])]
    tally = bundle.get("tally") or {}
    committees = bundle.get("committees") or []
    briefs = [_normalize_brief(b, committees, members) for b in (bundle.get("briefs") or [])]
    reviews = [_normalize_review(r) for r in (bundle.get("reviews") or [])]
    verdict = bundle.get("verdict", "")
    factions_raw = bundle.get("factions", "")
    framed = bundle.get("framed", "")
    anon = bundle.get("anonMap") or {}
    conv = bundle.get("convergence", 0)
    run_stats = bundle.get("runStats") or {}
    ts = timestamp or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    stance_lbl = {**STANCE_LBL, **(bundle.get("stanceLabels") or {})}

    S = split_sections(verdict)
    senate_vote = _vote_block(tally, _sec(S, "the vote"), stance_lbl) if committees else ""
    senate_factions = _faction_block(_sec(S, "faction map"), factions_raw) if committees else ""
    committee_briefs = _brief_cards(briefs)

    one_thing = re.sub(r"\s+", " ", _sec(S, "one thing")).strip()
    # anonMap values: int committee index -> "A=Committee 3"; string (anonymize.py's
    # map, e.g. {"Response A": "Committee 3"}) -> rendered as-is.
    anon_str = ", ".join(
        f"{k}={v}" if isinstance(v, str) else f"{k}=Committee {v + 1}"
        for k, v in sorted(anon.items()))

    repl = {
        "{{slug}}": html.escape(slug), "{{mode}}": html.escape(mode), "{{timestamp}}": html.escape(ts),
        "{{question_raw}}": html.escape(raw_title),
        "{{question_framed}}": html.escape(framed),
        "{{mode_banner}}": _banner(mode, tier, members, native_model, model_ids, run_stats),
        "{{diversity_scorecard}}": _scorecard(members, tally, conv),
        "{{senate_vote}}": senate_vote,
        "{{senate_factions}}": senate_factions,
        "{{verdict_one_thing}}": md_inline(one_thing) or "See the recommendation.",
        "{{verdict_recommendation}}": md_block(_sec(S, "recommendation")),
        "{{verdict_agrees}}": md_block(_sec(S, "where the council agrees")),
        "{{verdict_clashes}}": md_block(_sec(S, "where the council clashes")),
        "{{verdict_blindspots}}": md_block(_sec(S, "blind spot")),
        "{{verdict_kill_criteria}}": md_block(_sec(S, "kill criteria")),
        "{{verdict_unknowns}}": md_block(_sec(S, "council doesn't know", "doesn't know", "does not know")),
        "{{committee_briefs}}": committee_briefs,
        "{{advisor_cards}}": _advisor_cards(members, stance_lbl, [k for k, _ in _vote_rows(tally)[0]]),
        "{{review_cards}}": _review_cards(reviews),
        "{{anonymization_map}}": html.escape(anon_str),
        # legacy template-comment placeholders (kept fillable for safety)
        "{{advisor_pack}}": html.escape(mode),
    }
    # strip the leading template instruction comment, then fill
    out = re.sub(r"^\s*<!--.*?-->\s*", "", template, count=1, flags=re.S)
    for k, v in repl.items():
        out = out.replace(k, v)
    out = _KNOWN_PLACEHOLDER.sub("", out)  # clear only OUR leftover placeholders, never injected {{...}}

    transcript = _build_transcript(bundle, slug=slug, date=date, ts=ts, mode=mode, tier=tier,
                                    members=members, committees=committees, briefs=briefs,
                                    reviews=reviews, verdict=verdict, factions_raw=factions_raw,
                                    framed=framed, tally=tally, anon=anon, conv=conv, model_ids=model_ids,
                                    run_stats=run_stats)
    return {"html": out, "transcript": transcript}


def _ballot_table(members):
    rows = ["| Seat | Kind | Vote | Conf | Load-bearing reason |", "|---|---|---|---|---|"]
    for m in _sorted_members(members):
        rows.append(f'| {m.get("label", "?")} | {m.get("kind", "?")} | {m.get("stance", "?")} '
                    f'| {m.get("confidence") or "–"} | {(m.get("reason") or "").replace("|", "/")} |')
    return "\n".join(rows)


def _build_transcript(bundle, *, slug, date, ts, mode, tier, members, committees, briefs,
                      reviews, verdict, factions_raw, framed, tally, anon, conv, model_ids,
                      run_stats=None):
    nf = sum(1 for m in members if m.get("kind") == "figure")
    ns = sum(1 for m in members if m.get("kind") == "style")
    nm = sum(1 for m in members if m.get("kind") == "model")
    t = [f"# Council Transcript — {slug}\n",
         f"**Date:** {ts}  ·  **Mode:** {mode} ({tier})  ·  **Seats:** {len(members)}\n"]
    stats = run_stats_line(run_stats, escape_html=False)
    if stats:
        t.append(f"**Run stats:** {stats}\n")
    t.append(f"## Framed Question\n\n```\n{framed}\n```\n")
    if (tally or {}).get("total") or any(m.get("stance") for m in members):   # modes 1-4 cast no ballots
        t.append(f"## The Vote\n\n{bundle.get('tallyStr', '')}\n\n### Ballots\n\n{_ballot_table(members)}\n")
    if committees:
        t.append("## Committees\n\n" + "\n".join(
            f"- **Committee {i + 1}:** {', '.join(c)}" for i, c in enumerate(committees)) + "\n")
    if factions_raw:
        t.append(f"## Clerk — Factions\n\n{factions_raw}\n")
    for b in briefs:
        name = b.get("label") or f"Committee {b.get('committee', 0) + 1}"
        t.append(f"## {name} Brief — {b.get('miniTally', '')}\n\n"
                 f"_Members: {', '.join(b.get('labels', []))}_\n\n{b.get('text', '')}\n")
    for i, r in enumerate(reviews):
        t.append(f"## Brief Peer Review {i + 1}\n\n{r}\n")
    t.append(f"## Chairman Verdict\n\n{verdict}\n")
    if any(m.get("analysis") for m in members):
        t.append("## Full Advisor Responses\n")
        for m in _sorted_members(members):
            if m.get("analysis"):
                head = f"### {m.get('label')} ({m.get('kind')})"
                if m.get("stance"):
                    head += f" — Option {m.get('stance')} (conf {m.get('confidence') or '–'})"
                reason = f"\n_Reason: {m['reason']}_\n" if m.get("reason") else ""
                t.append(f"{head}\n\n{m['analysis']}\n{reason}")
    meta = {
        "schema_version": 1, "mode": mode.lower(), "tier_strategy": tier,
        "panel": {"figures": nf, "styles": ns, "models": nm, "total": len(members)},
        "model_seats": model_ids or [m["label"] for m in members if m.get("kind") == "model"],
        "tally": tally, "committee_map": committees, "anonymization_map": anon, "convergence": conv,
    }
    t.append("## Metadata\n\n```yaml\n" + json.dumps(meta, indent=2) + "\n```\n")
    return "\n".join(t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle-file", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--raw-title", default=None,
                    help="the user's question, for the report H1. Prefer the bundle key `rawTitle`: "
                         "a question on the command line is shell-interpolated ($97, backticks).")
    ap.add_argument("--template", default=str(Path(__file__).resolve().parent.parent / "report-template.html"))
    ap.add_argument("--out-dir", default=os.environ.get("COUNCIL_LOG_DIR", str(Path.home() / "council-log")))
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    ap.add_argument("--mode", default=None,
                    help="Models | Figures | Styles | Mixed | Senate. Required unless the bundle has "
                         "committees (then it defaults to Senate): the banner and index state it as fact.")
    ap.add_argument("--tier", default="Tiered")
    ap.add_argument("--native-model", default="Sonnet 4.6")
    ap.add_argument("--model-ids", default="", help="comma-separated OpenRouter model ids for the banner")
    args = ap.parse_args()
    # slug and date become part of a file name, so they must not be able to leave --out-dir
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.slug) or ".." in args.slug:
        ap.error("--slug may only contain letters, digits, '.', '_' and '-'")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        ap.error("--date must be YYYY-MM-DD")

    bundle = json.loads(Path(args.bundle_file).read_text())
    mode = args.mode or ("Senate" if bundle.get("committees") else None)
    if not mode:
        ap.error("--mode is required for a bundle without committees (Models, Figures, Styles or Mixed)")
    raw_title = args.raw_title or bundle.get("rawTitle")
    if not raw_title:
        ap.error("no title: set `rawTitle` in the bundle (preferred) or pass --raw-title")
    if not _sec(split_sections(bundle.get("verdict", "")), "recommendation"):
        raise SystemExit("render_report: the verdict has no '## The Recommendation' section, so the report "
                         "would come out blank. The chairman must use '## ' section headers; re-run it.")
    model_ids = [s.strip() for s in args.model_ids.split(",") if s.strip()] or None
    out = build_report(bundle, template=Path(args.template).read_text(), slug=args.slug,
                       date=args.date, raw_title=raw_title, mode=mode, tier=args.tier,
                       native_model=args.native_model, model_ids=model_ids)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"council-{args.date}-{args.slug}.html"
    trans_path = out_dir / f"council-{args.date}-{args.slug}-transcript.md"
    html_path.write_text(out["html"])
    trans_path.write_text(out["transcript"])
    print(f"HTML: {html_path}")
    print(f"TRANSCRIPT: {trans_path}")


if __name__ == "__main__":
    main()
