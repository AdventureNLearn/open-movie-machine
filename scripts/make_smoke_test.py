#!/usr/bin/env python3
"""
Movie Machine - smoke test.

Creates a tiny 2-shot demo project (color bars, clean test tones, silence) in a temporary
folder, builds it with scripts/build_episode.py, and checks the result:
24 fps, exact frame count, -14 LUFS (+/- 0.5), true peak <= -1.4 dBTP, 0 decode errors.
Also checks that --dry-run writes nothing.

Usage:
  python3 scripts/make_smoke_test.py [--keep] [--out-dir DIR]

Generated media stays in the temporary folder (or --out-dir) and is ignored by git.
Every external command is an argument list with a minimal environment (PATH, HOME, TMPDIR, LANG).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")


def safe_env():
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace", env=safe_env(), shell=False)


SHOT_LIST = """# Smoke Test Episode: Shot List v1

Frame rate: 24 fps

## 2. Shot list

### SCENE 1 (0:00 to 0:08, 2 shots, 8 s)

| Shot | In | Out | Sec | Scene | Framing and lens feel | Camera move | Lighting | Characters | Dialogue / SFX | Lip sync | Transition to next shot |
|---|---|---|---|---|---|---|---|---|---|---|---|
| SM-01 | 0:00 | 0:04 | 4 | Test scene | Wide | Locked | Flat | none | Test tone line 1 | no | Cut to SM-02 |
| SM-02 | 0:04 | 0:08 | 4 | Test scene | Medium | Locked | Flat | none | Test tone line 2 | no | Fade to black |
"""

AUDIO_BUS = """row_id,bus,cue_id,snd_or_mus_id,shot_id,file,in_frame,out_frame,gain_db,fade_in_frames,fade_out_frames,prelap_frames,duck_db,duck_attack_ms,duck_release_ms,loop_or_trim,palette,notes
DIA-0001,dialogue,LINE-001,VO-001,SM-01,dialogue/line-001.wav,12,72,0,0,0,0,,,,,,Test line 1
DIA-0002,dialogue,LINE-002,VO-002,SM-02,dialogue/line-002.wav,108,168,0,0,0,0,,,,,,Test line 2
MUS-0001,music,CUE-001,MUS-001,SM-01,music/bed.wav,0,192,-10,12,24,0,6,150,400,trim,,Music bed ducked under dialogue
SFX-0001,sfx,CUE-002,SND-001,SM-01,sfx/ping.wav,84,96,-6,0,0,0,,,,trim,,Zero-fade SFX: anti-click fade expected
AMB-0001,ambience,CUE-003,SND-002,SM-02,ambience/room.wav,96,192,-12,0,0,0,,,,loop,,Zero-fade ambience: anti-click fade expected
AMB-0002,ambience,SILENCE-SM-02,SILENCE,SM-02,,180,192,,,,,,,,silence,,Intentional silence
"""


def ff(args):
    r = run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + args)
    if r.returncode != 0:
        raise SystemExit(f"ffmpeg failed: {r.stderr}")


def make_project(root: Path) -> None:
    (root / "clips").mkdir(parents=True)
    for d in ("dialogue", "music", "sfx", "ambience"):
        (root / "audio" / d).mkdir(parents=True)
    ff(["-f", "lavfi", "-i", "smptebars=size=1280x720:rate=24", "-t", "4", "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-crf", "18", str(root / "clips" / "SM-01.mp4")])
    ff(["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24", "-t", "4", "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-crf", "18", str(root / "clips" / "SM-02.mp4")])
    a = root / "audio"
    ff(["-f", "lavfi", "-i", "sine=frequency=330:duration=2.2", "-af", "afade=t=in:d=0.05,afade=t=out:st=2.15:d=0.05",
        "-ar", "48000", "-ac", "1", str(a / "dialogue" / "line-001.wav")])
    ff(["-f", "lavfi", "-i", "sine=frequency=440:duration=2.2", "-af", "afade=t=in:d=0.05,afade=t=out:st=2.15:d=0.05",
        "-ar", "48000", "-ac", "1", str(a / "dialogue" / "line-002.wav")])
    ff(["-f", "lavfi", "-i", "sine=frequency=110:duration=8", "-ar", "48000", "-ac", "2", str(a / "music" / "bed.wav")])
    ff(["-f", "lavfi", "-i", "sine=frequency=880:duration=0.5", "-ar", "48000", "-ac", "1", str(a / "sfx" / "ping.wav")])
    ff(["-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.3:duration=1.5:seed=7", "-ar", "48000", "-ac", "2",
        str(a / "ambience" / "room.wav")])
    (root / "SHOT-LIST.md").write_text(SHOT_LIST, encoding="utf-8")
    (root / "AUDIO-BUS.csv").write_text(AUDIO_BUS, encoding="utf-8")


def check_output(mp4: Path):
    results = {}
    p = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
             "stream=r_frame_rate,nb_read_frames,width,height", "-of", "json", str(mp4)])
    import json
    st = json.loads(p.stdout)["streams"][0]
    results["resolution"] = f"{st['width']}x{st['height']}"
    results["frame_rate"] = st["r_frame_rate"]
    results["frames"] = int(st["nb_read_frames"])
    d = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(mp4), "-f", "null", "-"])
    results["decode_errors"] = len([l for l in d.stderr.splitlines() if l.strip()]) + (1 if d.returncode else 0)
    e = run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(mp4), "-map", "0:a:0", "-af", "ebur128=peak=true",
             "-f", "null", "-"])
    summ = e.stderr[e.stderr.rfind("Summary:"):]
    results["lufs"] = float(re.search(r"I:\s+(-?[\d.]+)\s+LUFS", summ).group(1))
    results["dbtp"] = float(re.search(r"Peak:\s+(-?[\d.]+)\s+dBFS", summ).group(1))
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="Movie Machine smoke test.")
    ap.add_argument("--out-dir", type=Path, default=None, help="Folder for the demo project (default: a temp folder).")
    ap.add_argument("--keep", action="store_true", help="Keep the temp folder.")
    args = ap.parse_args()

    root = args.out_dir.resolve() if args.out_dir else Path(tempfile.mkdtemp(prefix="moviemachine-smoke-"))
    root.mkdir(parents=True, exist_ok=True)
    print(f"Demo project: {root}")
    make_project(root)
    out = root / "output" / "smoke-test.mp4"
    phone = root / "output" / "smoke-test-phone.mp4"
    common = ["--shots", str(root / "SHOT-LIST.md"), "--clips", str(root / "clips"),
              "--audio-manifest", str(root / "AUDIO-BUS.csv"), "--audio-root", str(root / "audio"),
              "--credits-seconds", "0"]

    dry = run([sys.executable, str(HERE / "build_episode.py")] + common + ["--out", str(out), "--dry-run"])
    print(dry.stdout.strip())
    dry_ok = dry.returncode == 0 and not out.exists()
    print(f"Dry run check: {'OK' if dry_ok else 'FAILED'}")

    b = run([sys.executable, str(HERE / "build_episode.py")] + common +
            ["--out", str(out), "--phone-copy", str(phone), "--strict-dialogue"])
    print(b.stdout.strip())
    if b.stderr.strip():
        print(b.stderr.strip())
    if not out.exists():
        print("SMOKE TEST FAILED: no output")
        return 1

    res = check_output(out)
    pres = check_output(phone) if phone.exists() else None
    report = (out.with_name(out.stem + "-report.md")).read_text(encoding="utf-8") if out.with_name(out.stem + "-report.md").exists() else ""
    anti = re.search(r"\| Anti-click fades applied \| (\d+) \|", report)

    checks = {
        "build exit code 0": b.returncode == 0,
        "dry run wrote nothing": dry_ok,
        "24 fps": res["frame_rate"] == "24/1",
        "192 frames (8 s)": res["frames"] == 192,
        "loudness -14 LUFS +/- 0.5": abs(res["lufs"] + 14.0) <= 0.5,
        "true peak <= -1.4 dBTP": res["dbtp"] <= -1.4,
        "0 decode errors": res["decode_errors"] == 0,
        "anti-click fades on 2 zero-fade rows": bool(anti) and anti.group(1) == "2",
        "0 dialogue overlaps": "overlaps: 0" in report,
        "phone copy passes loudness and peak": bool(pres) and abs(pres["lufs"] + 14.0) <= 0.5 and pres["dbtp"] <= -1.4,
    }
    print("\nSmoke test results (main output):")
    for k, v in res.items():
        print(f"  {k}: {v}")
    if pres:
        print("Phone copy:")
        for k, v in pres.items():
            print(f"  {k}: {v}")
    print("\nChecks:")
    for k, v in checks.items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    ok = all(checks.values())
    print("\nSMOKE TEST PASSED" if ok else "\nSMOKE TEST FAILED")
    if not args.out_dir and not args.keep:
        shutil.rmtree(root, ignore_errors=True)
    else:
        print(f"Kept: {root}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
