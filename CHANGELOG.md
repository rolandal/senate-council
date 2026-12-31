# Changelog

## Unreleased · Gates that fail when they should

A review found that four of the five gates passed on input they were built to
reject. Every fix below has a regression test that failed first.

- **`check_quorum.py`** — a seat has returned only if its row carries an answer.
  A row with `ok: false` or blank `content` (which `council_models.py` emits for
  every failed seat) no longer satisfies the gate, so losing all model seats is
  caught again. Kind is read from the roster, so rows need not carry it. A seat
  returned twice fails the gate. New report keys: `failed`, `duplicates`.
- **`tally_ballots.py`** — with `--options A,B,C` the English article "a" was a
  vote for A ("Negotiate a delayed start" counted as A). A one-letter option now
  counts only when it leads the stance and is followed by punctuation, or when
  exactly one "Option X" is named; anything else keeps its own bucket. An
  explicit `ABSTAIN` is an abstention and can no longer lead the vote.
  `**BALLOT:**`, `- BALLOT:`, `### BALLOT:` and `key: value` fields now parse.
- **`check_inputs.py`** — an empty prompt list fails. The whole framed question
  must be present, not its first 80 characters. `--fingerprint` is normalized. A
  framed file that is itself a placeholder (`undefined`) is rejected.
- **`council_models.py`** — a null, blank or empty-list answer is a failed seat
  (retried once), not a success. List-of-parts content is joined. A 4xx other
  than 408/429 is not retried (a retired model id is a 404). A roster of fewer
  than 3 seats needs all of them, so one-model Mixed presets no longer exit
  non-zero on success. The key is redacted from error text and a key file with a
  second line is refused. Rows carry `kind: "model"`. Model seats get the same
  ballot instruction as native seats.
- **`render_report.py`** — runs on Python 3.9 (it was a syntax error before
  3.12). The vote block follows the real tally, so YES/NO and open ballots
  render, and abstentions are summed from both tally fields. `stanceLabels`,
  `--slug` and `--mode` are HTML-escaped. Non-voting modes no longer show vote
  metrics, stance chips or an empty "The Vote" section. A `###` sub-heading
  stays inside its verdict section. Numbered lists with blank lines between
  items render as one list. A simulated tier is shown in the banner. `--mode` is
  required unless the bundle has committees. The title can come from the bundle
  (`rawTitle`). `--slug` cannot leave `--out-dir`. A verdict with no
  recommendation section exits non-zero. The leftover default stance labels are
  gone.
### Models roster: latest and greatest, automatically

- **`resolve_models.py`** — "newest ID not on an exclude list" seated whatever
  shipped last: a restricted security model at $40/$200 per million tokens, a
  mid-tier Gemini, and in June a `-fast` variant that has since been retired (a
  dead seat). The rule is now the newest model in the top price tier of the lab's
  current wave, confirmed by a probe. Restricted, speed-tier and serving variants
  (`cyber`, `fast`, `:batch`) are never seats. Each seat records its release date
  and price. `--date` defaults to today and must be a date. `--write` refuses to
  save fewer than 3 seats, so a failed refresh cannot erase a good roster.
- **Council home** (`$COUNCIL_HOME`, default `~/.claude/council/`) — a refresh is
  saved there, not into the checkout, so it no longer dirties the clone the skill
  is installed from. The dispatcher and the detector prefer that copy. `--out`
  writes elsewhere (how the bundled roster is refreshed).
- **Auto-refresh** — a roster older than 30 days is refreshed before the run
  instead of only warned about, and the user is told which seats changed.
- **Bundled roster re-resolved 2026-12-30** — GPT-6.3 Astra, Gemini 4 Carbon,
  Grok 4.7, Claude Fable 5.2, DeepSeek V4 Pro (0813). All five answered a live
  round.
- **`council_models.py`** — every call carries `max_tokens` (default 16000,
  `--max-tokens`). Uncapped, OpenRouter priced each call at the model's full
  output limit and refused the three dearest seats with 402 on an $8 balance. A
  seat refused with 402 while its siblings were in flight gets one more turn
  alone. HTTP errors keep the API's own message. Rows carry `http_status`.

### Private seats without a private fork

- **Local overlay** — `overlay.md` and `packs/` in the council home hold private
  seats and standing rules (triggers → packs, context skills, deploy target).
  `detect-providers.sh` reports the overlay path, now in every mode, and SKILL.md
  Stage 0E applies it. Overlay seats pass through the same gates.

### Star request

- Kept, and it now works. `gh repo star` is not a gh command, so a yes ended in
  an error. It uses the REST call, writes its marker before asking, skips people
  who have already starred, and still acts only on an explicit yes.

### Housekeeping

- `docs/recaps/` is ignored. ARCHITECTURE no longer claims a pre-commit hook.
- Tests: 169 → 255.

## v1.4 — 2026-07-02 · Gates everywhere, mechanical anonymization, resumable runs

Ten smaller hardening/quality-of-life improvements, all additive and backward
compatible.

- **`scripts/council_models.py`** — `--retries` flag (default 1 extra attempt)
  with backoff, plus per-seat token-usage capture (`attempts`, `usage` keys on
  every result).
- **`scripts/anonymize.py`** — mechanizes the A–Z peer-review anonymization step
  (deterministic seed, strips identifying keys, returns `{anonymized, map, seed}`).
  SKILL.md's Stage 3 (and Senate Stage 3c) now run this instead of instructing
  the orchestrating agent to hand-shuffle.
- **`scripts/detect-providers.sh`** — now also emits `roster_resolved_at` /
  `roster_age_days` / `roster_stale`; SKILL.md warns (does not block) when the
  roster is stale and points at `resolve_models.py --write`.
- **The input-integrity gate now runs in every mode**, not just Senate —
  Critical Behavior 8 / `check_inputs.py` moves into Stage 2 for Models,
  Figures, Styles, and Mixed, since the silent-confabulation failure it catches
  isn't Senate-specific.
- **`scripts/build_index.py`** — scans `council-log/` and writes a searchable
  `index.json` + standalone dark `index.html`; SKILL.md's Output stage runs it
  after every render, and Stage 1's lazy-load table points prior-council lookups
  at the index instead of grepping filenames.
- **`scripts/kill_criteria.py`** — a standing ledger of every chairman verdict's
  Kill Criteria across runs (`kill-criteria.json`/`.md`), with `--check` reporting
  overdue/upcoming items; SKILL.md refreshes it after every render and Stage 1
  now surfaces overdue criteria on related topics when a new council convenes.
- **`scripts/render_report.py`** — optional bundle key `runStats`
  (`{seats, durationSec, tokens, modelSpend}`) renders a compact cost/latency
  line inside the existing honesty banner; absent, output is unchanged.
- **`scripts/run_state.py`** — resumable run checkpoints (`init`/`save`/`status`
  against a manifest) so a Senate run interrupted mid-pipeline resumes at the
  right stage instead of restarting from zero. New "Run State & Resume" section
  in SKILL.md.
- Docs: `ARCHITECTURE.md` file map + resilience/testing sections and
  `skill/README.md` updated for the four new scripts.
- Tests: 98 → 162 (coverage for all six new/changed scripts plus the
  runStats banner line).

## v1.3 — 2026-06-26 · Input-integrity gate + golden fixture

Lessons from a second Senate run (a fictional, repo-safe relocation dilemma built
as a regression fixture). The headline: a member can vote on a question it never
received, and the run still looks perfect.

- **`scripts/check_inputs.py`** — input-integrity gate run right after convene,
  before quorum. Verifies every member prompt actually contained the framed
  question; exits non-zero listing any seat whose prompt does not. Closes the most
  dangerous failure mode: when the question doesn't reach a member (an empty side
  channel, an unfilled template variable), the model does **not** error — it
  confabulates a plausible answer from breadcrumbs in the prompt and casts a
  real-looking ballot. Observed live: 31 seats once deliberated on
  `THE FRAMED QUESTION:\nundefined`; 29 produced on-topic-looking analyses, only 2
  said "undefined" out loud. **No response-level check can catch this** —
  confabulation is built to look real — so the gate checks the *input* delivered,
  not the output. SKILL.md adds this as Critical Behavior 8 and a mandatory Senate
  step.
- **`scripts/render_report.py`** — vote labels are now data-driven via
  `bundle["stanceLabels"]` (e.g. `{A: "Relocate", B: "Stay put"}`). A/B/C mean
  nothing on their own; what they stand for is defined by *each question's* ballot
  options. Decouples the renderer from any one scenario; backward compatible.
- **Golden render fixture** (`tests/fixtures/relocation-senate.*`) — a full,
  repo-safe 36-seat Senate captured as a byte-for-byte snapshot of `build_report()`
  (HTML + transcript), locking the renderer/template against silent regressions.
  Also the canonical example. `tests/regen_golden.py` regenerates it after an
  intentional renderer change.
- Report footer + README now carry a build credit (*built with `roland.bot`*).
- Tests: 89 → 98 (golden snapshot + input-gate coverage).

## v1.2 — 2026-06-26 · Senate hardening (first live run)

Lessons from the first live Senate run (a 36-seat personal decision).

- **`scripts/check_quorum.py`** — roster-integrity gate run before the reduce.
  Fails (exits non-zero) on a quorum shortfall **or any whole-kind drop**. Closes
  the bug where all 5 model seats were silently lost and the verdict was
  synthesized on 31/36 seats — a naive ≥75% quorum (86%) would have passed it.
- **`scripts/render_report.py`** — fills `report-template.html` from a run bundle
  and writes both the HTML and the transcript, so the output is never
  hand-templated. Senate-aware (vote bar, faction map, committee briefs); degrades
  cleanly to modes 1-4. Reproduces the first live report byte-for-byte.
- **`tally_ballots.py --options A,B,C`** — canonicalizes named-option stances so
  `"Option C — …"`, `"Option C"`, and `"C"` count as one stance. Fixes a latent
  fragmented-tally bug in the native flow (the live run dodged it only because its
  members used a forced enum).
- SKILL.md: mandatory quorum gate in the Senate flow; tally step now passes
  `--options` for named ballots; Output points at the renderer; framing stage now
  spends one clarifying question on the highest-leverage unknown (the live run
  burned a whole blind-spots section on an un-asked sole-caregiver assumption).
- **The Advocate seat** — a mandatory extra seat (when the user has a detectable
  leaning) whose job is the strongest good-faith case FOR the user's current
  position, so a converging house can't bury it with only a reviewer footnote in
  dissent. Voice = whichever is stronger: a fitting figure or the new
  position-agnostic **Advocate lens** (`packs/styles/extras.md`, parameterized by
  `{user_position}`; excluded from the standing style union). New Critical
  Behavior 7 + Stage 1C; Senate roster counts it like any seat (≈37 with it).
- +21 tests (8 quorum, 7 render, 4 tally canonicalization, 2 advocate) → 89 green.

## v1.1 — 2026-06-25 · Mode 5 Senate

The whole-house mode for ultra-hard calls. Convenes the union of every pack
(~36 seats: all figures + styles + real models); each member casts a structured
ballot, and a caucus+clerk map-reduce produces an exact vote tally, named
factions, and a chairman synthesis (9-section verdict — adds The Vote + The
Faction Map). New pure scripts `tally_ballots.py` (ballot parse + tally) and
`assign_committees.py` (balanced diverse committee sort); new `packs/senate/`
pack; runtime tier flag (`senate` / `senate max` / `senate express`). Prior tests
stay green; Senate adds parse/tally/committee/pack/template/router tests.

## v1.0 — 2026-06-25

First release of the 4-mode Council, wrapping the existing `llm-council` skill.

- **Engine:** one member-agnostic pipeline (Frame → parallel Convene → anonymized A–E
  peer review → Opus chairman → HTML + transcript), four interchangeable rosters.
- **Mode 1 · Models:** real OpenRouter dispatch, latest flagship per lab resolved live;
  capability detection + honesty banner (never silently simulates).
- **Mode 2 · Figures:** 23-figure bench — 18 ported from council-of-high-intelligence +
  5 new (Jane Jacobs, Grace Hopper, Naval Ravikant, Paul Graham, Elon Musk); triads index.
- **Mode 3 · Styles:** the original skill, preserved as the regression anchor;
  opt-in extras (Systems Thinker, Inverter, Red Team).
- **Mode 4 · Mixed:** first-class; presets (Heavyweight / Red Team / Founder's Room) +
  custom builder; hybrid dispatch.
- **Cross-cutting:** "name-the-flaw-to-update" anti-conformity reviewer rule; dissent
  quota (counterfactual reviewer when >70% converge); per-member timeout + graceful
  degradation; report mode/honesty banner + epistemic diversity scorecard; chairman
  Kill Criteria + What-the-Council-Doesn't-Know sections; transcript metadata block.
- **Safety:** live skill snapshotted to `~/.claude/.skill-backups/llm-council-20260625/`;
  skill symlinked from this repo (single source of truth).
- **Tests:** 36 passing (pack validation + both scripts with mocked HTTP).

Backup of the pre-refactor skill: `~/.claude/.skill-backups/llm-council-20260625/`.
