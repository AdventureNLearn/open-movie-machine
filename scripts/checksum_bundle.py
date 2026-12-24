#!/usr/bin/env python3
"""SHA-256 checksum write, verify, and immutable superseded archive.

Usage:
  python3 scripts/checksum_bundle.py write --root my-episode --out my-episode/SHA256SUMS.txt
  python3 scripts/checksum_bundle.py verify --root my-episode --sums my-episode/SHA256SUMS.txt
  python3 scripts/checksum_bundle.py archive --root my-episode --file clips/SC-01.mp4 --archive my-episode/archive

write walks a project root and records checksums of regular files, skipping
common junk and the output checksum file itself. Paths in the manifest are
relative. archive copies a file into archive/superseded-<id>/ and refuses to
overwrite an existing archived object with a different checksum.

Safe defaults: no network, argument lists only, paths must stay inside --root.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import omm_manifest as om  # noqa: E402

SKIP_DIR_NAMES = {
    ".git", "__pycache__", ".pytest_cache", ".venv", "venv", ".mypy_cache",
    ".ruff_cache", ".idea", ".vscode",
}
SKIP_FILE_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".swp"}


def iter_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES for part in rel_parts):
            continue
        if p.name in SKIP_FILE_NAMES or p.suffix in SKIP_SUFFIXES:
            continue
        yield p


def write_sums(root: Path, out: Path, extra_skip: Optional[Path] = None) -> int:
    lines: List[str] = []
    n = 0
    out_res = out.resolve()
    extra_res = extra_skip.resolve() if extra_skip else None
    for p in iter_files(root):
        if p.resolve() == out_res or (extra_res and p.resolve() == extra_res):
            continue
        rel = p.relative_to(root).as_posix()
        om.check_rel_path(rel, "file")
        digest = om.sha256_file(p)
        lines.append(f"{digest}  {rel}")
        n += 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return n


def parse_sums(path: Path) -> List[Tuple[str, str]]:
    rows: List[Tuple[str, str]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split(None, 1)
        if len(parts) != 2:
            raise om.ManifestError(f"{path.name} line {lineno}: expected '<sha256>  <relative-path>'")
        digest, rel = parts
        if not om.HEX64_RE.fullmatch(digest):
            raise om.ManifestError(f"{path.name} line {lineno}: not a SHA-256 hex digest")
        om.check_rel_path(rel.strip(), f"{path.name} line {lineno}")
        rows.append((digest.lower(), rel.strip()))
    if not rows:
        raise om.ManifestError(f"{path.name}: no checksum rows")
    return rows


def verify_sums(root: Path, sums: Path) -> List[str]:
    fails: List[str] = []
    for digest, rel in parse_sums(sums):
        try:
            full = om.resolve_inside(root, rel, rel)
        except om.ManifestError as e:
            fails.append(str(e))
            continue
        if not full.is_file():
            fails.append(f"missing: {rel}")
            continue
        got = om.sha256_file(full)
        if got != digest:
            fails.append(f"mismatch: {rel}")
    return fails


def archive_file(root: Path, rel: str, archive_root: Path, tag: Optional[str]) -> Dict[str, str]:
    src = om.resolve_inside(root, rel, "file")
    if not src.is_file():
        raise om.ManifestError(f"File not found: {rel}")
    digest = om.sha256_file(src)
    stamp = tag or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest_dir = archive_root / f"superseded-{stamp}"
    dest = dest_dir / Path(rel).name
    dest_dir.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        existing = om.sha256_file(dest)
        if existing != digest:
            raise om.ManifestError(
                f"Refusing to overwrite archived file {dest.name} (checksums differ). "
                "Choose a new --tag."
            )
        action = "already_present"
    else:
        shutil.copy2(src, dest)
        action = "copied"
    receipt = dest_dir / "ARCHIVE-RECEIPT.json"
    sidecar = {
        "source_path": rel,
        "archived_as": dest.name,
        "sha256": digest,
        "action": action,
        "immutable": True,
        "tag": stamp,
        "notes": "Superseded archive. Do not overwrite. Restore by copying back into the working tree.",
    }
    receipt.write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")
    sums = dest_dir / "SHA256SUMS.txt"
    sums.write_text(f"{digest}  {dest.name}\n", encoding="utf-8")
    return sidecar


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SHA-256 checksum write, verify, and superseded archive.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("write", help="Write a SHA256SUMS.txt for files under --root.")
    w.add_argument("--root", type=Path, required=True)
    w.add_argument("--out", type=Path, required=True)
    w.add_argument("--dry-run", action="store_true")

    v = sub.add_parser("verify", help="Verify a SHA256SUMS.txt against --root.")
    v.add_argument("--root", type=Path, required=True)
    v.add_argument("--sums", type=Path, required=True)

    a = sub.add_parser("archive", help="Copy a file into an immutable superseded archive.")
    a.add_argument("--root", type=Path, required=True)
    a.add_argument("--file", required=True, help="Relative path inside --root.")
    a.add_argument("--archive", type=Path, required=True, help="Archive directory (created if missing).")
    a.add_argument("--tag", default=None, help="Archive folder tag (default: UTC timestamp).")
    a.add_argument("--dry-run", action="store_true")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "write":
            root = args.root.resolve()
            if not root.is_dir():
                raise om.ManifestError(f"Not a directory: {args.root}")
            if args.dry_run:
                n = sum(1 for _ in iter_files(root))
                print(f"Dry run: would checksum {n} files, nothing written.")
                return 0
            n = write_sums(root, args.out)
            print(f"Wrote {n} checksums to {args.out}")
            return 0
        if args.cmd == "verify":
            root = args.root.resolve()
            fails = verify_sums(root, args.sums)
            if fails:
                for f in fails:
                    print(f"FAIL  {f}", file=sys.stderr)
                return 2
            print(f"OK  {args.sums}")
            return 0
        if args.cmd == "archive":
            root = args.root.resolve()
            om.check_rel_path(args.file, "--file")
            if args.dry_run:
                src = om.resolve_inside(root, args.file, "--file")
                if not src.is_file():
                    raise om.ManifestError(f"File not found: {args.file}")
                print(f"Dry run: would archive {args.file} ({om.sha256_file(src)}), nothing written.")
                return 0
            sidecar = archive_file(root, args.file, args.archive, args.tag)
            print(json.dumps(sidecar, indent=2))
            return 0
    except om.ManifestError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
