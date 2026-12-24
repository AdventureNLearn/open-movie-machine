#!/usr/bin/env python3
"""Validate generic production examples; optionally splice a tiny proof slice.

Usage:
  python3 scripts/make_production_examples.py
  python3 scripts/make_production_examples.py --ffmpeg --out-dir output/examples-proof

Without --ffmpeg this only validates committed JSON/Markdown (no media, no writes
except an optional --report). With --ffmpeg it builds a 4-shot synthetic proof
slice using build_episode.py (color bars / testsrc, not example artwork).

Safe defaults: argument lists, minimal env, no network.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EXAMPLES = ROOT / "examples"
SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")


def safe_env():
    import os
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run(cmd: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", env=safe_env(), shell=False,
    )


def validate_examples() -> int:
    r = run([sys.executable, str(HERE / "validate_manifest.py"), "--dir", str(EXAMPLES)])
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    if r.returncode != 0:
        return r.returncode
    gate = run([
        sys.executable, str(HERE / "continuity_gate.py"),
        "--review", str(EXAMPLES / "02-proof-slice" / "CONTINUITY-REVIEW.json"),
        "--shot-status", str(EXAMPLES / "02-proof-slice" / "SHOT-STATUS.json"),
        "--turnaround", str(EXAMPLES / "02-proof-slice" / "TURNAROUND-CAMERAS.json"),
        "--dry-run",
    ])
    sys.stdout.write(gate.stdout)
    sys.stderr.write(gate.stderr)
    return gate.returncode


def ff(args: List[str]) -> None:
    r = run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + args)
    if r.returncode != 0:
        raise SystemExit(f"ffmpeg failed: {r.stderr}")


def build_proof_slice(out_dir: Path) -> int:
    root = out_dir
    (root / "clips").mkdir(parents=True, exist_ok=True)
    for d in ("dialogue", "sfx", "ambience"):
        (root / "audio" / d).mkdir(parents=True, exist_ok=True)
    src = EXAMPLES / "02-proof-slice"
    shutil.copyfile(src / "SHOT-LIST.md", root / "SHOT-LIST.md")
    shutil.copyfile(src / "AUDIO-BUS.csv", root / "AUDIO-BUS.csv")
    for i, name in enumerate(("HF-01", "HF-02", "HF-03", "HF-04"), start=1):
        src_filter = "smptebars" if i % 2 else "testsrc2"
        ff(["-f", "lavfi", "-i", f"{src_filter}=size=1280x720:rate=24", "-t", "4",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "18",
            str(root / "clips" / f"{name}.mp4")])
    a = root / "audio"
    ff(["-f", "lavfi", "-i", "sine=frequency=330:duration=2.5",
        "-af", "afade=t=in:d=0.05,afade=t=out:st=2.4:d=0.05",
        "-ar", "48000", "-ac", "1", str(a / "dialogue" / "RIO-001.wav")])
    ff(["-f", "lavfi", "-i", "sine=frequency=880:duration=4", "-ar", "48000", "-ac", "1",
        str(a / "sfx" / "crane.wav")])
    ff(["-f", "lavfi", "-i", "sine=frequency=660:duration=0.4", "-ar", "48000", "-ac", "1",
        str(a / "sfx" / "latch.wav")])
    ff(["-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.2:duration=2:seed=3",
        "-ar", "48000", "-ac", "2", str(a / "ambience" / "harbor.wav")])
    out = root / "output" / "proof-slice.mp4"
    cmd = [
        sys.executable, str(HERE / "build_episode.py"),
        "--shots", str(root / "SHOT-LIST.md"),
        "--clips", str(root / "clips"),
        "--audio-manifest", str(root / "AUDIO-BUS.csv"),
        "--audio-root", str(root / "audio"),
        "--out", str(out),
        "--profile", "iteration_720p24",
        # Synthetic fixtures are not pre-balanced to -16 LUFS. Keep 720p / -16 / -1.8
        # from the profile, but use loudnorm so this splice is reproducible.
        # Productions with a mix already at target should omit this override
        # (profile default limiter_mode is limit-only).
        "--limiter-mode", "normalize",
        "--json-report", str(root / "output" / "qa-receipt.json"),
    ]
    dry = run(cmd + ["--dry-run"])
    sys.stdout.write(dry.stdout)
    if dry.returncode != 0 or out.exists():
        sys.stderr.write(dry.stderr)
        print("ERROR: dry-run failed or wrote output", file=sys.stderr)
        return 2
    b = run(cmd)
    sys.stdout.write(b.stdout)
    if b.stderr.strip():
        sys.stderr.write(b.stderr)
    if b.returncode != 0:
        return b.returncode
    print(f"Proof slice written: {out}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Validate generic production examples.")
    ap.add_argument("--ffmpeg", action="store_true", help="Also splice a synthetic proof slice.")
    ap.add_argument("--out-dir", type=Path, default=None, help="Folder for --ffmpeg output.")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)

    code = validate_examples()
    if code != 0:
        print("EXAMPLE VALIDATION FAILED")
        return code
    print("EXAMPLE VALIDATION PASSED")
    if not args.ffmpeg:
        return 0
    if shutil.which("ffmpeg", path=safe_env().get("PATH")) is None:
        print("ERROR: ffmpeg not on PATH", file=sys.stderr)
        return 2
    root = args.out_dir.resolve() if args.out_dir else Path(tempfile.mkdtemp(prefix="omm-examples-"))
    root.mkdir(parents=True, exist_ok=True)
    try:
        return build_proof_slice(root)
    finally:
        if not args.out_dir and not args.keep:
            shutil.rmtree(root, ignore_errors=True)
        else:
            print(f"Kept: {root}")


if __name__ == "__main__":
    sys.exit(main())
