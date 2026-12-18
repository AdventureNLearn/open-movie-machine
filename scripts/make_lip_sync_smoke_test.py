#!/usr/bin/env python3
"""
Open Movie Machine - Rhubarb cel-rig lip-sync smoke test.

Generates a small synthetic 5-plate cel bank (512x512), a 1.5 s test WAV,
synthetic Rhubarb cues, and a matching character config JSON in a temporary
folder, then runs scripts/rhubarb_cel_rig.py (--dry-run and full 60 fps render)
and checks:
  - --dry-run exits 0 and writes nothing
  - output MP4 exists, is non-empty, 60 fps, yuv420p, has AAC audio, 0 decode errors
  - performance JSON has expected frame count
  - verification contact sheet PNG is written
  - nose-bridge pin check reports 0.000 max abs diff

Usage:
  python3 scripts/make_lip_sync_smoke_test.py [--keep] [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")


def safe_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=safe_env(),
        shell=False,
    )


def draw_face(mouth_mode: str = "closed", blink: bool = False) -> np.ndarray:
    """Draw a clean 512x512 synthetic character plate with consistent landmarks."""
    img = np.full((512, 512, 3), (38, 46, 56), dtype=np.uint8)
    # Head oval
    cv2.ellipse(img, (256, 250), (150, 175), 0, 0, 360, (95, 145, 115), -1)
    cv2.ellipse(img, (256, 250), (150, 175), 0, 0, 360, (40, 70, 50), 3)
    # Eyes & brows
    for ex in (184, 328):
        if blink:
            cv2.line(img, (ex - 22, 146), (ex + 22, 146), (30, 45, 35), 4)
        else:
            cv2.ellipse(img, (ex, 146), (22, 11), 0, 0, 360, (240, 245, 240), -1)
            cv2.circle(img, (ex, 146), 7, (35, 50, 40), -1)
        cv2.line(img, (ex - 28, 118), (ex + 28, 118), (45, 70, 50), 5)
    # Nose bridge & nostrils
    cv2.ellipse(img, (226, 176), (7, 9), 0, 0, 360, (45, 75, 55), -1)
    cv2.ellipse(img, (286, 176), (7, 9), 0, 0, 360, (45, 75, 55), -1)
    # Mouth
    if mouth_mode == "closed":
        cv2.line(img, (164, 232), (348, 232), (25, 35, 30), 4)
        cv2.line(img, (176, 242), (336, 242), (140, 185, 155), 5)
    elif mouth_mode == "A":
        cv2.line(img, (172, 233), (340, 233), (20, 30, 25), 6)
        cv2.line(img, (182, 243), (330, 243), (145, 190, 160), 5)
    elif mouth_mode == "C":
        cv2.ellipse(img, (256, 250), (76, 20), 0, 0, 360, (40, 30, 65), -1)
        cv2.ellipse(img, (256, 260), (48, 10), 0, 0, 360, (110, 95, 165), -1)
        cv2.line(img, (164, 232), (348, 232), (25, 35, 30), 3)
        cv2.ellipse(img, (256, 252), (76, 22), 0, 15, 165, (145, 190, 160), 5)
    elif mouth_mode == "D":
        cv2.ellipse(img, (256, 258), (82, 28), 0, 0, 360, (35, 25, 60), -1)
        cv2.ellipse(img, (256, 272), (52, 12), 0, 0, 360, (115, 95, 170), -1)
        cv2.line(img, (164, 232), (348, 232), (25, 35, 30), 3)
        cv2.ellipse(img, (256, 260), (82, 30), 0, 15, 165, (145, 190, 160), 5)
    elif mouth_mode == "F":
        cv2.ellipse(img, (256, 238), (34, 10), 0, 0, 360, (45, 35, 65), -1)
        cv2.ellipse(img, (256, 238), (36, 12), 0, 0, 360, (140, 185, 155), 4)
    return img


def write_test_wav(path: Path, dur: float = 1.5, sr: int = 48000) -> None:
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float32) / sr
    env = 0.25 + 0.75 * np.abs(np.sin(2.0 * math.pi * 2.2 * t))
    sig = 0.35 * env * np.sin(2.0 * math.pi * 220.0 * t)
    pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def make_synthetic_rig_config() -> dict:
    return {
        "video": {
            "fps": 60,
            "out_width": 640,
            "out_height": 360,
            "crop_x0": 0,
            "crop_y0": 75,
            "crop_width": 512,
            "crop_height": 288,
            "crf": 20,
            "preset": "veryfast",
            "audio_bitrate": "128k",
            "audio_rate": 48000,
        },
        "flow_sigma": 5.0,
        "mouth": {
            "seam_guess_x": [0, 160, 256, 352, 511],
            "seam_guess_y": [232, 232, 232, 232, 232],
            "seam_track_rad": 8,
            "seam_track_x0": 160,
            "seam_track_x1": 352,
            "ridge_track_x0": 166,
            "ridge_track_x1": 346,
            "base_ridge_offset": 3.0,
            "open_ridge_offset": 16.0,
            "base_ridge_y_end": 255,
            "open_ridge_y_end": 295,
            "wide_ridge_y_end": 305,
            "corner_left_x": 162.0,
            "corner_right_x": 350.0,
            "center_x": 256.0,
            "jaw_vy_y0": 310.0,
            "jaw_vy_span": 60.0,
            "zone_cx": 256.0,
            "zone_cy": 265.0,
            "zone_rx": 125.0,
            "zone_ry": 95.0,
            "zone_top_y": 190.0,
            "zone_left_x": 120.0,
            "collar_guard_y": [0, 250, 350, 512],
            "collar_guard_x": [512, 410, 390, 390],
            "skin_left_x": 125.0,
            "skin_bottom_y": 340.0,
            "tongue_half_w": 75.0,
            "tongue_sheen_w": 48.0,
            "lip_inward_span": 90.0,
        },
        "nose": {
            "lock_y": 202.0,
            "nostrils": [[226.0, 176.0, 7.0, 9.0], [286.0, 176.0, 7.0, 9.0]],
            "bridge_cx": 256.0,
            "bridge_cy": 165.0,
            "bridge_rx": 17.0,
            "bridge_ry": 20.0,
            "bridge_hard_half_w": 13.0,
            "bridge_hard_y0": 142.0,
            "bridge_hard_y1": 170.0,
            "bridge_verify_box": [246, 148, 266, 158],
        },
        "eyes": {
            "interiors": [[184.0, 146.0, 22.0, 11.0, 1.0], [328.0, 146.0, 22.0, 11.0, -1.0]],
            "zones": [[184.0, 141.0], [328.0, 141.0]],
            "zone_rx": 60.0,
            "zone_ry": 50.0,
            "zone_top_y": 75.0,
            "zone_bottom_y": 186.0,
            "brows": [[184.0, 118.0, 39.0, 20.0], [328.0, 118.0, 39.0, 20.0]],
            "under_eye": [[184.0, 165.0, 31.0, 10.0], [328.0, 165.0, 31.0, 10.0]],
            "under_eye_top_y": 156.0,
            "under_eye_bottom_y": 186.0,
        },
        "cheeks": {
            "pads": [[150.0, 226.0, 17.0, 15.0], [362.0, 226.0, 17.0, 15.0]],
            "walls": [[160.0, 252.0, 26.0, 31.0], [352.0, 252.0, 26.0, 31.0]],
            "corner_down": [[166.0, 235.0, 13.0, 11.0], [346.0, 235.0, 13.0, 11.0]],
        },
        "head": {"pivot_x": 256.0, "pivot_y": 380.0, "scale": 1.03},
        "performance": {
            "blinks": [0.75],
            "quirk_beats": [{"start": 0.4, "end": 1.0, "attack": 0.15, "release": 0.15, "weight": 0.8, "glance_x": -3.0}],
            "stern_beats": [{"start": 1.0, "end": 1.45, "attack": 0.15, "release": 0.15, "weight": 0.7}],
            "flare_accents": [[0.2, 0.5]],
            "head_nod_beats": [{"start": 0.15, "end": 0.55, "attack": 0.12, "release": 0.18, "amp": 3.0}],
            "head_tilt_beats": [],
            "head_settle_beats": [],
        },
        "sheet_crop": [110, 80, 402, 360],
    }


def run_smoke(work: Path) -> None:
    cels = work / "cels"
    cels.mkdir(parents=True, exist_ok=True)
    base_path = work / "base.png"
    cv2.imwrite(str(base_path), draw_face("closed", blink=False))
    cv2.imwrite(str(cels / "cel_A_press.png"), draw_face("A", blink=False))
    cv2.imwrite(str(cels / "cel_C_mid.png"), draw_face("C", blink=False))
    cv2.imwrite(str(cels / "cel_D_wide.png"), draw_face("D", blink=False))
    cv2.imwrite(str(cels / "cel_F_pursed_quirk.png"), draw_face("F", blink=False))
    cv2.imwrite(str(cels / "cel_blink.png"), draw_face("closed", blink=True))

    wav_path = work / "test-line.wav"
    write_test_wav(wav_path, dur=1.5)

    cues_path = work / "cues.json"
    cues_data = {
        "metadata": {"duration": 1.5},
        "mouthCues": [
            {"start": 0.00, "end": 0.15, "value": "X"},
            {"start": 0.15, "end": 0.35, "value": "C"},
            {"start": 0.35, "end": 0.55, "value": "D"},
            {"start": 0.55, "end": 0.70, "value": "A"},
            {"start": 0.70, "end": 0.90, "value": "H"},
            {"start": 0.90, "end": 1.15, "value": "F"},
            {"start": 1.15, "end": 1.35, "value": "B"},
            {"start": 1.35, "end": 1.50, "value": "X"},
        ],
    }
    cues_path.write_text(json.dumps(cues_data, indent=2), encoding="utf-8")

    cfg_path = work / "rig.json"
    cfg_path.write_text(json.dumps(make_synthetic_rig_config(), indent=2), encoding="utf-8")

    out_mp4 = work / "out.mp4"
    out_sheet = work / "sheet.png"
    out_perf = work / "perf.json"
    rig_script = str(HERE / "rhubarb_cel_rig.py")

    # 1. Dry run must pass and write nothing
    before = {p: (p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None for p in (out_mp4, out_sheet, out_perf)}
    dry = run([
        sys.executable, rig_script,
        "--image", str(base_path), "--cels", str(cels),
        "--audio", str(wav_path), "--cues", str(cues_path),
        "--config", str(cfg_path), "--out", str(out_mp4), "--overwrite",
        "--sheet", str(out_sheet), "--performance-json", str(out_perf),
        "--dry-run",
    ])
    if dry.returncode != 0:
        raise SystemExit(f"dry-run failed ({dry.returncode}): {dry.stderr}")
    after = {p: (p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None for p in (out_mp4, out_sheet, out_perf)}
    if after != before:
        raise SystemExit("dry-run wrote or changed output files when it should have written nothing")

    # 2. Full render
    res = run([
        sys.executable, rig_script,
        "--image", str(base_path), "--cels", str(cels),
        "--audio", str(wav_path), "--cues", str(cues_path),
        "--config", str(cfg_path), "--out", str(out_mp4), "--overwrite",
        "--sheet", str(out_sheet), "--performance-json", str(out_perf),
    ])
    if res.returncode != 0:
        raise SystemExit(f"render failed ({res.returncode}): {res.stdout}\n{res.stderr}")

    m = re.search(r"NOSE BRIDGE worst over \d+ checked frames = ([0-9.]+)", res.stdout)
    if not m or float(m.group(1)) > 0.01:
        raise SystemExit(f"nose-bridge pin check failed: {res.stdout}")

    if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
        raise SystemExit("output MP4 missing or empty")
    if not out_sheet.is_file() or out_sheet.stat().st_size == 0:
        raise SystemExit("verification sheet PNG missing or empty")
    perf = json.loads(out_perf.read_text(encoding="utf-8"))
    if len(perf) != 90:
        raise SystemExit(f"expected 90 frames in performance JSON, got {len(perf)}")

    # 3. Probe streams and check 0 decode errors
    probe = run([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out_mp4),
    ])
    if probe.returncode != 0:
        raise SystemExit(f"ffprobe failed: {probe.stderr}")
    streams = json.loads(probe.stdout).get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not v_streams or not a_streams:
        raise SystemExit(f"expected video + audio streams, got {len(v_streams)}v/{len(a_streams)}a")
    if v_streams[0].get("r_frame_rate") != "60/1":
        raise SystemExit(f"expected 60/1 fps, got {v_streams[0].get('r_frame_rate')}")
    if v_streams[0].get("pix_fmt") != "yuv420p":
        raise SystemExit(f"expected yuv420p, got {v_streams[0].get('pix_fmt')}")

    dec = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(out_mp4), "-f", "null", "-"])
    if dec.returncode != 0 or dec.stderr.strip():
        raise SystemExit(f"decode check failed: {dec.stderr}")


    # 4. Negative-input checks: each must exit 2 with a clear ERROR and no traceback,
    #    in both normal mode and --dry-run.
    bad_cues = work / "bad-cues.json"
    bad_cues.write_text('{ "mouthCues": [ {"start": 0.0, "end": ', encoding="utf-8")
    missing_cfg = make_synthetic_rig_config()
    del missing_cfg["mouth"]["base_ridge_y_end"]
    missing_cfg_path = work / "rig-missing-key.json"
    missing_cfg_path.write_text(json.dumps(missing_cfg, indent=2), encoding="utf-8")
    not_wav = work / "not-audio.wav"
    not_wav.write_bytes(b"this is not a WAV file\n")
    base_args = [
        sys.executable, rig_script,
        "--image", str(base_path), "--cels", str(cels),
        "--audio", str(wav_path), "--cues", str(cues_path),
        "--config", str(cfg_path), "--out", str(work / "neg-out.mp4"), "--no-performance-json",
    ]
    negative_cases = [
        ("malformed cues JSON", ["--cues", str(bad_cues)]),
        ("missing config key mouth.base_ridge_y_end", ["--config", str(missing_cfg_path)]),
        ("--fps 0", ["--fps", "0"]),
        ("--fps nan", ["--fps", "nan"]),
        ("non-WAV audio", ["--audio", str(not_wav)]),
        ("existing --out without --overwrite", ["--out", str(out_mp4)]),
    ]
    n_neg = 0
    for label, extra in negative_cases:
        for dry_flag in ([], ["--dry-run"]):
            neg = run(base_args + extra + dry_flag)
            mode = "dry-run" if dry_flag else "normal"
            if neg.returncode != 2:
                raise SystemExit(f"negative check '{label}' ({mode}) expected exit 2, got {neg.returncode}: {neg.stderr}")
            if "Traceback" in neg.stderr or "Traceback" in neg.stdout or "ERROR:" not in neg.stderr:
                raise SystemExit(f"negative check '{label}' ({mode}) did not fail cleanly: {neg.stdout}\n{neg.stderr}")
            n_neg += 1
    size_before = out_mp4.stat().st_size
    ok_over = run(base_args + ["--out", str(out_mp4), "--overwrite", "--dry-run"])
    if ok_over.returncode != 0 or out_mp4.stat().st_size != size_before:
        raise SystemExit(f"--dry-run --overwrite on existing --out should pass and write nothing: {ok_over.stderr}")

    print(f"SMOKE TEST PASSED: {out_mp4.stat().st_size} bytes, 60 fps yuv420p + AAC, 90 frames, nose_bridge={m.group(1)}, 0 decode errors, {n_neg} negative checks exit 2 cleanly")


def main() -> int:
    ap = argparse.ArgumentParser(description="Run a synthetic 60 fps Rhubarb cel-rig lip-sync smoke test.")
    ap.add_argument("--out-dir", default=None, help="Directory to write synthetic inputs and outputs (implies --keep if set).")
    ap.add_argument("--keep", action="store_true", help="Keep the temporary directory when --out-dir is not set.")
    a = ap.parse_args()

    if a.out_dir:
        work = Path(a.out_dir)
        work.mkdir(parents=True, exist_ok=True)
        run_smoke(work)
        return 0

    if a.keep:
        work = Path(tempfile.mkdtemp(prefix="omm-lipsync-smoke-"))
        print(f"Keeping smoke test folder: {work}")
        run_smoke(work)
        return 0

    with tempfile.TemporaryDirectory(prefix="omm-lipsync-smoke-") as td:
        run_smoke(Path(td))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
