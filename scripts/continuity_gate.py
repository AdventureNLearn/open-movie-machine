#!/usr/bin/env python3
"""Sequence-level cut-to-cut spatial continuity hard gate.

This is a process gate, not a computer-vision tool. It reads a continuity
review JSON (see templates/CONTINUITY-REVIEW.example.json) and fails if:

  * the Visual Bible is not locked (required before parallel sequence lanes)
  * any adjacent-shot axis is unreviewed or failed
    (silhouette, screen_direction, set_architecture, prop_persistence,
     lighting_temperature)

Optional: --shot-status checks that reviewed shots exist in the checkpoint
manifest. Optional: --require-turnaround validates a 4-camera block JSON.

Exit codes: 0 all gates passed, 2 input error, 4 gate failed.
--dry-run validates and prints, writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import omm_manifest as om  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Cut-to-cut spatial continuity hard gate.")
    ap.add_argument("--review", type=Path, required=True, help="CONTINUITY-REVIEW JSON.")
    ap.add_argument("--shot-status", type=Path, default=None, help="Optional SHOT-STATUS JSON.")
    ap.add_argument("--turnaround", type=Path, default=None, help="Optional turnaround camera-block JSON.")
    ap.add_argument("--allow-unlocked-bible", action="store_true",
                    help="Do not fail when visual_bible_locked is false (not recommended).")
    ap.add_argument("--report", type=Path, default=None, help="Optional JSON report path.")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    fails: List[str] = []
    try:
        review = om.validate_continuity(om.load_json(args.review), where=args.review.name)
        fails.extend(om.continuity_failures(review, require_bible_lock=not args.allow_unlocked_bible))

        if args.shot_status:
            status = om.validate_shot_status(om.load_json(args.shot_status), where=args.shot_status.name)
            known = {s["shot_id"] for s in status["shots"]}
            for pair in review["pairs"]:
                for key in ("from_shot", "to_shot"):
                    if pair[key] not in known:
                        fails.append(f"{pair[key]} is not in {args.shot_status.name}")

        turnaround_ok = None
        if args.turnaround:
            om.validate_turnaround(om.load_json(args.turnaround), where=args.turnaround.name)
            turnaround_ok = True
    except om.ManifestError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    report = {
        "sequence_id": review["sequence_id"],
        "visual_bible_locked": review["visual_bible_locked"],
        "pairs": len(review["pairs"]),
        "turnaround_ok": turnaround_ok,
        "failures": fails,
        "pass": not fails,
    }
    if fails:
        for f in fails:
            print(f"GATE FAIL: {f}", file=sys.stderr)
    else:
        print(f"OK  continuity gate passed for {review['sequence_id']} ({len(review['pairs'])} pairs)")

    if args.report and not args.dry_run:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.dry_run:
        print("Dry run: inputs checked, nothing written.")
    return 0 if not fails else 4


if __name__ == "__main__":
    sys.exit(main())
