#!/usr/bin/env bash
# Council capability detection (run in every mode).
# Prints a single JSON object to stdout. Never prints the key itself.
#
# Council home: $COUNCIL_HOME, default ~/.claude/council. Per-user state that must
# not live in the git checkout: a refreshed roster.md and an optional private
# overlay.md (+ packs/). "overlay" is the overlay file's path, or null.
#
# Roster staleness: resolved_at is parsed out of the roster that will actually be
# dispatched (the council home's roster.md if present, else the bundled
# skill/packs/models/roster.md, relative to this script's location, not the cwd)
# and compared against "today" to flag a roster that hasn't been re-resolved in
# >30 days. Override "today" for deterministic tests with DETECT_TODAY=YYYY-MM-DD.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COUNCIL_HOME_DIR="${COUNCIL_HOME:-${HOME}/.claude/council}"
ROSTER_FILE="${SCRIPT_DIR}/../packs/models/roster.md"
if [ -f "${COUNCIL_HOME_DIR}/roster.md" ]; then ROSTER_FILE="${COUNCIL_HOME_DIR}/roster.md"; fi

KEYFILE="${HOME}/.claude/.openrouter-key"
key_present=false
if [ -n "${OPENROUTER_API_KEY:-}" ] || { [ -f "$KEYFILE" ] && [ -s "$KEYFILE" ]; }; then
  key_present=true
fi

have() { command -v "$1" >/dev/null 2>&1 && printf true || printf false; }
claude=$(have claude); codex=$(have codex); gemini=$(have gemini); ollama=$(have ollama)

if [ "$key_present" = true ]; then tier=real; else tier=claude-only; fi

# Parse roster resolved_at + compute age/staleness via embedded python3 (a hard
# dependency of this skill), and report the overlay path (python does the JSON
# escaping). Emits a single-line JSON fragment with just these four keys, which we
# splice into the final object below. Never crashes: a missing/unparsable roster
# yields nulls and roster_stale=false, and the || guard below maps ANY python
# failure to the same nulls so a single JSON object is always printed.
roster_fields=$(ROSTER_FILE="$ROSTER_FILE" OVERLAY_FILE="${COUNCIL_HOME_DIR}/overlay.md" DETECT_TODAY="${DETECT_TODAY:-}" python3 <<'PYEOF'
import datetime
import json
import os
import re

roster_file = os.environ["ROSTER_FILE"]
overlay_file = os.environ["OVERLAY_FILE"]
today_override = os.environ.get("DETECT_TODAY", "").strip()

resolved_at = None
try:
    with open(roster_file, "r", encoding="utf-8") as f:
        text = f.read()
    m = re.search(r'"?resolved_at"?\s*[:=]\s*"?(\d{4}-\d{2}-\d{2})"?', text)
    if m:
        resolved_at = m.group(1)
except (OSError, ValueError):   # ValueError covers a roster that is not UTF-8
    resolved_at = None

age_days = None
stale = False
if resolved_at:
    try:
        resolved_date = datetime.date.fromisoformat(resolved_at)
        today = (datetime.date.fromisoformat(today_override)
                 if today_override else datetime.date.today())
        age_days = (today - resolved_date).days
        stale = age_days > 30
    except ValueError:
        resolved_at, age_days, stale = None, None, False

print(json.dumps({
    "roster_resolved_at": resolved_at,
    "roster_age_days": age_days,
    "roster_stale": stale,
    "overlay": overlay_file if os.path.isfile(overlay_file) else None,
})[1:-1])
PYEOF
) || roster_fields='"roster_resolved_at": null, "roster_age_days": null, "roster_stale": false, "overlay": null'

cat <<JSON
{"openrouter_key": ${key_present}, "clis": {"claude": ${claude}, "codex": ${codex}, "gemini": ${gemini}, "ollama": ${ollama}}, "claude_models": ["opus", "sonnet", "haiku", "fable"], "tier": "${tier}", ${roster_fields}}
JSON
