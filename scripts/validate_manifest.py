#!/usr/bin/env python3
"""Validate optional Open Movie Machine JSON manifests.

Usage:
  python3 scripts/validate_manifest.py --file templates/PROJECT-MANIFEST.example.json
  python3 scripts/validate_manifest.py --dir examples/01-talking-avatar
  python3 scripts/validate_manifest.py --file path.json --schema omm.canon_registry.v1

Exit codes: 0 ok, 2 input error. Writes nothing unless --report is set.
Safe defaults: no network, argument lists only, relative paths in manifests.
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


def collect(args: argparse.Namespace) -> List[Path]:
    files: List[Path] = []
    if args.file:
        files.extend(args.file)
    if args.dir:
        for d in args.dir:
            if not d.is_dir():
                raise om.ManifestError(f"Not a directory: {d}")
            files.extend(om.iter_json_files(d))
    # De-dupe while keeping order.
    seen = set()
    out: List[Path] = []
    for p in files:
        r = p.resolve()
        if r in seen:
            continue
        seen.add(r)
        out.append(p)
    if not out:
        raise om.ManifestError("No JSON files to validate (pass --file and/or --dir)")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Validate Open Movie Machine JSON manifests.")
    ap.add_argument("--file", type=Path, action="append", default=[], help="JSON file (repeatable).")
    ap.add_argument("--dir", type=Path, action="append", default=[], help="Directory to scan for *.json.")
    ap.add_argument("--schema", default=None, help="Require this schema id on every file.")
    ap.add_argument("--report", type=Path, default=None, help="Optional JSON report path.")
    ap.add_argument("--dry-run", action="store_true", help="Validate and print; write nothing.")
    args = ap.parse_args(argv)

    try:
        files = collect(args)
    except om.ManifestError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    results = []
    errors = 0
    skipped = 0
    for path in files:
        item = {"path": str(path), "ok": False, "schema": None, "error": None, "skipped": False}
        try:
            data = om.load_json(path)
            if args.schema is None and not (
                isinstance(data, dict) and isinstance(data.get("schema"), str)
                and data["schema"].startswith("omm.")
            ):
                item["skipped"] = True
                skipped += 1
                print(f"SKIP  {path}  (no omm.* schema)")
                results.append(item)
                continue
            sid, _ = om.validate_any(data, where=path.name, schema=args.schema)
            item["ok"] = True
            item["schema"] = sid
            print(f"OK  {path}  ({sid})")
        except om.ManifestError as e:
            item["error"] = str(e)
            errors += 1
            print(f"FAIL  {path}: {e}", file=sys.stderr)
        results.append(item)

    report = {
        "checked": len(results),
        "failed": errors,
        "skipped": skipped,
        "files": results,
    }
    if args.report and not args.dry_run:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.dry_run:
        print("Dry run: inputs checked, nothing written.")
    return 0 if errors == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
