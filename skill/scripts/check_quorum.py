#!/usr/bin/env python3
"""Verify the collected Senate responses match the dispatched roster.

Guards the reduce stage against silently synthesizing a verdict on the wrong
house. Catches two failure modes a raw quorum ratio misses:

  - WHOLE-KIND DROPS — e.g. all model seats lost. That is only 5/36 = 14% of the
    house, so a naive ">=75% returned" still passes, yet the entire cross-model
    diversity (the whole point of the Senate) is gone. (This actually happened:
    model seats passed via a workflow `args` object arrived empty and the reduce
    ran on 31 of 36 seats.)
  - NAMED-SEAT DROPS — any specific seat that was dispatched but never returned.

A seat has "returned" only if its row carries an answer. council_models.py emits a
row for EVERY seat, failures included (`ok: false, content: ""`), so a row with
`ok: false` or blank `content` is a failed seat, not a returned one. A seat's kind
is read from the roster, so response rows do not need to carry `kind`. A label
returned more often than it was dispatched fails the gate too: it would vote twice.

Pure core (`check_quorum`) for unit tests; a CLI that prints a JSON report and
EXITS NON-ZERO when the bar isn't met, so a bash/workflow gate hard-fails instead
of proceeding to synthesize.

  python3 check_quorum.py --roster-file seats.json --responses-file responses.json
                          [--quorum 0.75] [--strict]

Both files are JSON arrays of seats. Roster seats need {label, kind}; response
rows need {label} and may carry {ok, content} (checked when present).
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

EXIT_QUORUM_FAIL = 2


def _by_kind(seats):
    return dict(Counter(s.get("kind", "?") for s in seats))


def _answered(seat):
    """True if this response row carries an answer (see module docstring)."""
    if seat.get("ok") is False:
        return False
    if "content" in seat and not str(seat["content"] or "").strip():
        return False
    return True


def check_quorum(expected, returned, quorum=0.75, strict=False):
    """Compare dispatched roster vs collected responses.

    expected: roster seats, each {label, kind}. returned: response rows, each
    {label} plus optional {ok, content}. Returns a report dict; `ok` is the gate.
    Default rule: pass only if the returned share meets `quorum`, no expected kind
    is entirely missing, and no seat returned twice. `strict=True` instead demands
    every dispatched seat returned.
    """
    exp_labels = [s.get("label") for s in expected if s.get("label")]
    exp_label_set = set(exp_labels)
    exp_counts = Counter(exp_labels)
    kind_of = {}
    for s in expected:
        if s.get("label"):
            kind_of.setdefault(s["label"], s.get("kind", "?"))

    labelled = [s for s in returned if s.get("label")]
    failed = sorted(s["label"] for s in labelled if not _answered(s))
    ret_counts = Counter(s["label"] for s in labelled if _answered(s))

    # Count by multiset intersection so a single physical response can't satisfy
    # multiple expected seats sharing a label (a dispatch dup must NOT pass the gate).
    matched = {lbl: min(n, ret_counts.get(lbl, 0)) for lbl, n in exp_counts.items()}
    returned_total = sum(matched.values())
    missing = []
    for lbl, n in exp_counts.items():
        missing += [lbl] * (n - matched[lbl])  # per-occurrence shortfall
    extra = sorted(set(ret_counts) - exp_label_set)
    duplicates = sorted(lbl for lbl, n in exp_counts.items() if ret_counts.get(lbl, 0) > n)

    exp_total = len(exp_labels)
    ratio = (returned_total / exp_total) if exp_total else 1.0

    exp_kinds = _by_kind(expected)
    ret_kinds = Counter()
    for lbl, n in matched.items():
        if n:
            ret_kinds[kind_of[lbl]] += n
    ret_kinds = dict(ret_kinds)
    dropped_kinds = sorted(k for k, n in exp_kinds.items() if n > 0 and ret_kinds.get(k, 0) == 0)

    if strict:
        ok = not missing and not duplicates
    else:
        ok = (ratio >= quorum) and (not dropped_kinds) and (not duplicates)

    return {
        "ok": ok,
        "expected": exp_total,
        "returned": returned_total,
        "quorum_ratio": round(ratio, 4),
        "quorum_required": quorum,
        "strict": strict,
        "missing": missing,
        "failed": failed,
        "duplicates": duplicates,
        "extra": extra,
        "dropped_kinds": dropped_kinds,
        "expected_by_kind": exp_kinds,
        "returned_by_kind": ret_kinds,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roster-file", required=True,
                    help="JSON array of dispatched seats, each {label, kind}")
    ap.add_argument("--responses-file", required=True,
                    help="JSON array of returned responses, each {label} plus optional {ok, content}")
    ap.add_argument("--quorum", type=float, default=0.75)
    ap.add_argument("--strict", action="store_true",
                    help="require every dispatched seat to return (no missing)")
    args = ap.parse_args()

    try:
        expected = json.loads(Path(args.roster_file).read_text())
        returned = json.loads(Path(args.responses_file).read_text())
    except (OSError, ValueError) as e:
        sys.stderr.write(f"QUORUM GATE could not read inputs: {e}\nDo NOT reduce.\n")
        raise SystemExit(EXIT_QUORUM_FAIL)
    report = check_quorum(expected, returned, quorum=args.quorum, strict=args.strict)
    print(json.dumps(report, indent=2))

    if not report["ok"]:
        kinds = ", ".join(report["dropped_kinds"]) or "—"
        sys.stderr.write(
            f"\nQUORUM FAIL: {report['returned']}/{report['expected']} seats returned "
            f"(ratio {report['quorum_ratio']}, need {report['quorum_required']}); "
            f"dropped kinds: {kinds}; missing {len(report['missing'])} seat(s), "
            f"of which {len(report['failed'])} came back failed or blank; "
            f"returned twice: {', '.join(report['duplicates']) or '—'}. "
            f"Do NOT reduce — fix dispatch and re-collect before the clerk/whips run.\n")
        raise SystemExit(EXIT_QUORUM_FAIL)


if __name__ == "__main__":
    main()
