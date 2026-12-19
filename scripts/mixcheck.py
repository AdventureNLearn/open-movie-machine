#!/usr/bin/env python3
"""mixcheck: audio, loudness, alignment, and rig-sync QC CLI.

Companion to platecheck.py for 60 fps plate and mix delivery checks.

Subcommands:
  audio    Check master WAV/MOV sample rate, channels, duration vs CUTS.csv,
           integrated loudness (LUFS-I), and true peak (dBTP).
  align    Measure dialogue-stem placement drift inside the master mix via
           coarse-to-fine normalized cross-correlation (Python stdlib only).
  rigsync  Inspect <cut>_raw-performance.json files against RIG.csv for length,
           missing lead offset, stuck mouth, and stepped 30fps-in-60fps pairs.

Requires Python 3.10+ stdlib and external ffmpeg/ffprobe on PATH.
Every external command is an argument list (never shell=True) with a minimal
environment containing only PATH, HOME, TMPDIR and LANG. No network access.
"""
from __future__ import annotations

import argparse
import array
import csv
import json
import math
import operator
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")

CUTS_REQUIRED_COLUMNS = ["cut", "in_frame", "out_frame", "frames", "fps"]
RIG_REQUIRED_COLUMNS = [
    "cut",
    "line",
    "dry_take",
    "plate_start",
    "line_start",
    "line_offset_in_plate",
    "frames",
]

ALIGN_SAMPLE_RATE = 8000
ENV_HOP = 40  # 5 ms bins at 8 kHz (200 Hz envelope)


class ManifestError(Exception):
    """Raised for an unreadable or malformed CUTS.csv or RIG.csv."""


@dataclass
class CutRow:
    cut: str
    in_frame: int
    out_frame: int
    frames: int
    fps: Fraction
    row: int


@dataclass
class RigRow:
    cut: str
    line: str
    dry_take: str
    plate_start: int
    line_start: int
    line_offset_in_plate: int
    frames: int
    row: int


# --------------------------------------------------------------------------- CSV loaders
def load_cuts(path: Path) -> list[CutRow]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = [h.strip() for h in (reader.fieldnames or [])]
            missing = [c for c in CUTS_REQUIRED_COLUMNS if c not in header]
            if missing:
                raise ManifestError(
                    f"{path.name}: missing required column(s): {', '.join(missing)}"
                )
            cuts: list[CutRow] = []
            for lineno, raw in enumerate(reader, start=2):
                row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k is not None}
                if not any(row.values()):
                    continue
                try:
                    c = CutRow(
                        cut=row["cut"],
                        in_frame=int(row["in_frame"]),
                        out_frame=int(row["out_frame"]),
                        frames=int(row["frames"]),
                        fps=Fraction(row["fps"]),
                        row=lineno,
                    )
                except (ValueError, ZeroDivisionError) as exc:
                    raise ManifestError(f"{path.name} line {lineno}: bad numeric value ({exc})") from None
                if not c.cut:
                    raise ManifestError(f"{path.name} line {lineno}: empty cut ID")
                if c.frames < 0 or c.fps <= 0:
                    raise ManifestError(f"{path.name} line {lineno}: frames must be >= 0 and fps > 0")
                cuts.append(c)
    except FileNotFoundError:
        raise ManifestError(f"cuts file not found: {path}") from None
    if not cuts:
        raise ManifestError(f"{path.name}: no cut rows")
    return cuts


def load_rig(path: Path) -> list[RigRow]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = [h.strip() for h in (reader.fieldnames or [])]
            missing = [c for c in RIG_REQUIRED_COLUMNS if c not in header]
            if missing:
                raise ManifestError(
                    f"{path.name}: missing required column(s): {', '.join(missing)}"
                )
            rows: list[RigRow] = []
            for lineno, raw in enumerate(reader, start=2):
                row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k is not None}
                if not any(row.values()):
                    continue
                try:
                    r = RigRow(
                        cut=row["cut"],
                        line=row["line"],
                        dry_take=row["dry_take"],
                        plate_start=int(row["plate_start"]),
                        line_start=int(row["line_start"]),
                        line_offset_in_plate=int(row["line_offset_in_plate"]),
                        frames=int(row["frames"]),
                        row=lineno,
                    )
                except ValueError as exc:
                    raise ManifestError(f"{path.name} line {lineno}: bad integer value ({exc})") from None
                if not r.cut:
                    raise ManifestError(f"{path.name} line {lineno}: empty cut ID")
                rows.append(r)
    except FileNotFoundError:
        raise ManifestError(f"rig file not found: {path}") from None
    if not rows:
        raise ManifestError(f"{path.name}: no rig rows")
    return rows


# --------------------------------------------------------------------------- subprocess helpers
def require_tools(*names: str) -> None:
    missing = [n for n in names if shutil.which(n) is None]
    if missing:
        raise SystemExit(f"error: required tool(s) not found on PATH: {', '.join(missing)}")


def safe_env() -> dict[str, str]:
    """Minimal environment for child processes: only PATH, HOME, TMPDIR and LANG."""
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    if not isinstance(cmd, list):
        raise TypeError("commands must be argument lists")
    return subprocess.run(
        cmd, capture_output=True, check=False, env=safe_env(), shell=False
    )


def probe_audio(path: Path) -> dict:
    """Probe the first audio stream (a:0) and container duration via ffprobe."""
    r = _run([
        "ffprobe", "-v", "error",
        "-show_entries", "stream=index,codec_type,sample_rate,channels,duration:format=duration",
        "-of", "json", str(path),
    ])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or "ffprobe failed")
    data = json.loads(r.stdout or b"{}")
    audio_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    fmt_dur = data.get("format", {}).get("duration")
    return {
        "audio": audio_streams[0] if audio_streams else None,
        "audio_count": len(audio_streams),
        "format_duration": _to_float(fmt_dur),
    }


def _to_float(val) -> float | None:
    if val is None or val == "N/A":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def measure_ebur128(path: Path) -> tuple[float | None, float | None]:
    """Run ffmpeg ebur128=peak=true on a:0 and parse Integrated LUFS and True Peak dBTP."""
    r = _run([
        "ffmpeg", "-v", "info", "-nostdin", "-i", str(path),
        "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-",
    ])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or "ffmpeg ebur128 failed")
    text = r.stderr.decode(errors="replace")
    idx = text.rfind("Summary:")
    summary = text[idx:] if idx != -1 else text

    m_lufs = re.search(r"Integrated loudness:\s*I:\s*(-?\d+(?:\.\d+)?|-?inf)\s*LUFS", summary, re.IGNORECASE)
    m_peak = re.search(r"True peak:\s*Peak:\s*(-?\d+(?:\.\d+)?|-?inf)\s*dBFS", summary, re.IGNORECASE)
    lufs = float(m_lufs.group(1)) if m_lufs else None
    peak = float(m_peak.group(1)) if m_peak else None
    return lufs, peak


def decode_mono_pcm(path: Path, sample_rate: int = ALIGN_SAMPLE_RATE) -> array.array:
    """Decode audio stream a:0 to signed 16-bit mono PCM at sample_rate."""
    r = _run([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path),
        "-map", "0:a:0", "-ac", "1", "-ar", str(sample_rate),
        "-f", "s16le", "-acodec", "pcm_s16le", "-",
    ])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or f"ffmpeg decode failed for {path.name}")
    raw = r.stdout
    if len(raw) % 2:
        raw = raw[:-1]
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


# --------------------------------------------------------------------------- subcommand: audio
def cmd_audio(args: argparse.Namespace) -> int:
    require_tools("ffprobe", "ffmpeg")
    try:
        cuts = load_cuts(Path(args.cuts))
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    master = Path(args.master)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    expected_sec = float(sum(Fraction(c.frames) / c.fps for c in cuts))
    ref_fps = float(cuts[0].fps)
    dur_tol_sec = args.dur_tol_frames / ref_fps

    failures: list[str] = []
    checks: dict[str, dict] = {}
    actual_sr: int | None = None
    actual_ch: int | None = None
    actual_dur: float | None = None
    lufs_i: float | None = None
    true_peak: float | None = None
    delta_sec: float | None = None
    delta_frames: float | None = None

    if not master.is_file():
        failures.append("MISSING_MASTER")
    else:
        try:
            info = probe_audio(master)
        except RuntimeError as exc:
            failures.append(f"PROBE_ERROR: {exc}")
            info = None

        if info is not None:
            a = info["audio"]
            if a is None:
                failures.append("NO_AUDIO_STREAM")
            else:
                actual_sr = int(a["sample_rate"]) if a.get("sample_rate") else None
                actual_ch = int(a["channels"]) if a.get("channels") is not None else None
                actual_dur = _to_float(a.get("duration"))
                if actual_dur is None:
                    actual_dur = info["format_duration"]

                sr_ok = actual_sr == args.sample_rate
                checks["sample_rate"] = {"ok": sr_ok, "actual": actual_sr, "expected": args.sample_rate}
                if not sr_ok:
                    failures.append("WRONG_SAMPLE_RATE")

                ch_ok = actual_ch == args.channels
                checks["channels"] = {"ok": ch_ok, "actual": actual_ch, "expected": args.channels}
                if not ch_ok:
                    failures.append("WRONG_CHANNELS")

                if actual_dur is None:
                    checks["duration"] = {"ok": False, "actual_sec": None, "expected_sec": expected_sec}
                    failures.append("DURATION_UNKNOWN")
                else:
                    delta_sec = actual_dur - expected_sec
                    delta_frames = delta_sec * ref_fps
                    dur_ok = abs(delta_sec) <= dur_tol_sec + 1e-6
                    checks["duration"] = {
                        "ok": dur_ok,
                        "actual_sec": round(actual_dur, 6),
                        "expected_sec": round(expected_sec, 6),
                        "delta_sec": round(delta_sec, 6),
                        "delta_frames": round(delta_frames, 3),
                        "tol_frames": args.dur_tol_frames,
                    }
                    if not dur_ok:
                        failures.append("DURATION_MISMATCH")

                try:
                    lufs_i, true_peak = measure_ebur128(master)
                except RuntimeError as exc:
                    failures.append(f"LOUDNESS_ERROR: {exc}")
                else:
                    lufs_ok = (
                        lufs_i is not None
                        and not math.isinf(lufs_i)
                        and abs(lufs_i - args.target_lufs) <= args.lufs_tol + 1e-9
                    )
                    checks["loudness_lufs"] = {
                        "ok": lufs_ok,
                        "actual": lufs_i if (lufs_i is not None and not math.isinf(lufs_i)) else str(lufs_i),
                        "target": args.target_lufs,
                        "tol": args.lufs_tol,
                    }
                    if not lufs_ok:
                        failures.append("LOUDNESS_OUT_OF_RANGE")

                    peak_ok = true_peak is not None and true_peak <= args.max_peak + 1e-9
                    checks["true_peak_dbtp"] = {
                        "ok": peak_ok,
                        "actual": true_peak if (true_peak is not None and not math.isinf(true_peak)) else str(true_peak),
                        "max": args.max_peak,
                    }
                    if not peak_ok:
                        failures.append("TRUE_PEAK_EXCEEDED")

    status = "FAIL" if failures else "PASS"
    rows = [
        ("sample_rate", f"{actual_sr} Hz" if actual_sr is not None else "-", f"{args.sample_rate} Hz",
         "PASS" if checks.get("sample_rate", {}).get("ok") else "FAIL"),
        ("channels", str(actual_ch) if actual_ch is not None else "-", str(args.channels),
         "PASS" if checks.get("channels", {}).get("ok") else "FAIL"),
        ("duration",
         f"{actual_dur:.4f}s (d={delta_frames:+.2f}f)" if (actual_dur is not None and delta_frames is not None) else "-",
         f"{expected_sec:.4f}s (+/-{args.dur_tol_frames}f)",
         "PASS" if checks.get("duration", {}).get("ok") else "FAIL"),
        ("loudness",
         f"{lufs_i:.2f} LUFS" if lufs_i is not None else "-",
         f"{args.target_lufs:.2f} +/-{args.lufs_tol:.2f} LUFS",
         "PASS" if checks.get("loudness_lufs", {}).get("ok") else "FAIL"),
        ("true_peak",
         f"{true_peak:.2f} dBTP" if true_peak is not None else "-",
         f"<= {args.max_peak:.2f} dBTP",
         "PASS" if checks.get("true_peak_dbtp", {}).get("ok") else "FAIL"),
    ]
    hdr = f"{'CHECK':<14} {'ACTUAL':<24} {'EXPECTED':<26} STATUS"
    print(f"MASTER: {master.name}")
    print(hdr)
    print("-" * len(hdr))
    for name, act, exp, st in rows:
        print(f"{name:<14} {act:<24} {exp:<26} {st}")
    detail = ", ".join(failures) if failures else "all checks passed"
    print(f"SUMMARY: {status}  ({detail})")

    report = {
        "tool": "mixcheck audio",
        "cuts_file": Path(args.cuts).name,
        "master_file": master.name,
        "spec": {
            "sample_rate": args.sample_rate,
            "channels": args.channels,
            "target_lufs": args.target_lufs,
            "lufs_tol": args.lufs_tol,
            "max_peak": args.max_peak,
            "dur_tol_frames": args.dur_tol_frames,
            "expected_duration_sec": round(expected_sec, 6),
        },
        "status": status,
        "failures": failures,
        "checks": checks,
    }
    report_path = out / "audio-report.json"
    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)
    print(f"wrote {report_path}")
    return 1 if failures else 0


# --------------------------------------------------------------------------- subcommand: align
def _dot(a, b) -> float:
    if hasattr(math, "sumprod"):
        return float(math.sumprod(a, b))
    return float(sum(map(operator.mul, a, b)))


def _envelope(samples: array.array, start: int, end: int, hop: int = ENV_HOP) -> list[float]:
    """Compute short-time mean-abs envelope over samples[start:end]."""
    out: list[float] = []
    limit = min(end, len(samples))
    pos = max(0, start)
    while pos + hop <= limit:
        chunk = samples[pos:pos + hop]
        out.append(sum(abs(x) for x in chunk) / hop)
        pos += hop
    return out


def _ncc_1d(signal: list[float], template: list[float], lag: int) -> float:
    """Normalized cross-correlation (zero-mean) of template at offset `lag` in signal."""
    n = len(template)
    if n == 0 or lag < 0 or lag + n > len(signal):
        return 0.0
    sub = signal[lag:lag + n]
    m_s = sum(sub) / n
    m_t = sum(template) / n
    ds = [x - m_s for x in sub]
    dt = [x - m_t for x in template]
    denom = math.sqrt(_dot(ds, ds) * _dot(dt, dt))
    if denom <= 1e-12:
        return 0.0
    return _dot(ds, dt) / denom


def _waveform_ncc(master: array.array, stem: array.array, lag: int) -> float:
    """Normalized cross-correlation of raw PCM stem at sample index `lag` in master."""
    n = len(stem)
    if n == 0 or lag < 0 or lag + n > len(master):
        return 0.0
    sub = master[lag:lag + n]
    num = _dot(sub, stem)
    e_m = _dot(sub, sub)
    e_s = _dot(stem, stem)
    denom = math.sqrt(e_m * e_s)
    if denom <= 1e-12:
        return 0.0
    return num / denom


def _select_active_substem(stem: array.array, max_len: int) -> tuple[array.array, int]:
    """If stem is longer than max_len samples, pick its highest-energy contiguous window."""
    if len(stem) <= max_len:
        return stem, 0
    step = ALIGN_SAMPLE_RATE // 10  # 0.1 s step
    best_e = -1.0
    best_off = 0
    for off in range(0, len(stem) - max_len + 1, step):
        seg = stem[off:off + max_len]
        e = _dot(seg, seg)
        if e > best_e:
            best_e = e
            best_off = off
    return stem[best_off:best_off + max_len], best_off


def measure_stem_offset(
    master: array.array,
    stem: array.array,
    expected_sec: float,
    sample_rate: int = ALIGN_SAMPLE_RATE,
    search_window_sec: float = 2.0,
) -> tuple[float, float]:
    """Return (measured_sec, correlation_score) for stem inside master near expected_sec."""
    if len(stem) == 0 or len(master) == 0:
        return expected_sec, 0.0

    # Cap correlation template to 3.0 s of highest-energy audio for speed.
    sub_stem, sub_off = _select_active_substem(stem, sample_rate * 3)
    if _dot(sub_stem, sub_stem) <= 1e-9:
        return expected_sec, 0.0

    expected_idx = int(round(expected_sec * sample_rate)) + sub_off
    win_samples = int(round(search_window_sec * sample_rate))
    min_lag = max(0, expected_idx - win_samples)
    max_lag = min(len(master) - len(sub_stem), expected_idx + win_samples)
    if max_lag < min_lag:
        return expected_sec, 0.0

    # Stage 1: Coarse envelope search at 200 Hz (5 ms resolution).
    master_end = max_lag + len(sub_stem)
    env_m = _envelope(master, min_lag, master_end, ENV_HOP)
    env_s = _envelope(sub_stem, 0, len(sub_stem), ENV_HOP)

    candidates: list[int] = []
    if len(env_s) >= 4 and len(env_m) >= len(env_s):
        scores = [(_ncc_1d(env_m, env_s, lag), lag) for lag in range(0, len(env_m) - len(env_s) + 1)]
        scores.sort(key=lambda item: item[0], reverse=True)
        min_sep_bins = max(1, int(0.025 * sample_rate / ENV_HOP))
        for _sc, lag in scores:
            if all(abs(lag - prev) >= min_sep_bins for prev in candidates):
                candidates.append(lag)
                if len(candidates) >= 3:
                    break
        cand_samples = [min_lag + c * ENV_HOP for c in candidates]
    else:
        cand_samples = [min(max(expected_idx, min_lag), max_lag)]

    # Always include expected_idx as a candidate in case of constant-amplitude tones (flat envelope).
    clamped_exp = min(max(expected_idx, min_lag), max_lag)
    if all(abs(clamped_exp - c) > ENV_HOP * 2 for c in cand_samples):
        cand_samples.append(clamped_exp)

    # Stage 2: Fine waveform correlation around each coarse candidate (+/- 15 ms).
    best_lag = clamped_exp
    best_corr = -1.0
    fine_radius = int(0.015 * sample_rate)  # +/- 120 samples at 8 kHz
    for center in cand_samples:
        lo = max(min_lag, center - fine_radius)
        hi = min(max_lag, center + fine_radius)
        local_best_lag = center
        local_best_corr = -1.0
        for lag in range(lo, hi + 1, 4):
            c = _waveform_ncc(master, sub_stem, lag)
            if c > local_best_corr:
                local_best_corr = c
                local_best_lag = lag
        for lag in range(max(min_lag, local_best_lag - 4), min(max_lag, local_best_lag + 4) + 1):
            c = _waveform_ncc(master, sub_stem, lag)
            if c > local_best_corr:
                local_best_corr = c
                local_best_lag = lag
        if local_best_corr > best_corr:
            best_corr = local_best_corr
            best_lag = local_best_lag

    measured_start_idx = best_lag - sub_off
    measured_sec = measured_start_idx / sample_rate
    return measured_sec, max(0.0, best_corr)


def cmd_align(args: argparse.Namespace) -> int:
    require_tools("ffmpeg")
    try:
        rig_rows = load_rig(Path(args.rig))
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    master = Path(args.master)
    if not master.is_file():
        print(f"error: master file not found: {master}", file=sys.stderr)
        return 1

    stems_dir = Path(args.stems_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    try:
        master_pcm = decode_mono_pcm(master, ALIGN_SAMPLE_RATE)
    except RuntimeError as exc:
        print(f"error: could not decode master audio: {exc}", file=sys.stderr)
        return 1

    results: list[dict] = []
    for row in rig_rows:
        expected_sec = row.line_start / args.fps
        stem_path = stems_dir / row.dry_take
        if not stem_path.is_file():
            results.append({
                "cut": row.cut,
                "line": row.line,
                "dry_take": row.dry_take,
                "expected_sec": round(expected_sec, 6),
                "measured_sec": None,
                "drift_ms": None,
                "drift_frames": None,
                "correlation_score": None,
                "status": "MISSING_STEM",
            })
            continue
        try:
            stem_pcm = decode_mono_pcm(stem_path, ALIGN_SAMPLE_RATE)
        except RuntimeError:
            results.append({
                "cut": row.cut,
                "line": row.line,
                "dry_take": row.dry_take,
                "expected_sec": round(expected_sec, 6),
                "measured_sec": None,
                "drift_ms": None,
                "drift_frames": None,
                "correlation_score": None,
                "status": "MISSING_STEM",
            })
            continue

        measured_sec, corr = measure_stem_offset(
            master_pcm,
            stem_pcm,
            expected_sec=expected_sec,
            sample_rate=ALIGN_SAMPLE_RATE,
            search_window_sec=args.search_window,
        )
        drift_sec = measured_sec - expected_sec
        drift_ms = drift_sec * 1000.0
        drift_frames = drift_sec * args.fps

        if corr < args.min_corr:
            status = "LOW_CONFIDENCE"
        elif abs(drift_frames) > args.max_drift_frames + 1e-6:
            status = "DRIFT_EXCEEDED"
        else:
            status = "PASS"

        results.append({
            "cut": row.cut,
            "line": row.line,
            "dry_take": row.dry_take,
            "expected_sec": round(expected_sec, 6),
            "measured_sec": round(measured_sec, 6),
            "drift_ms": round(drift_ms, 3),
            "drift_frames": round(drift_frames, 3),
            "correlation_score": round(corr, 4),
            "status": status,
        })

    hdr = f"{'CUT':<6} {'LINE':<8} {'EXP(s)':<9} {'MEAS(s)':<9} {'DRIFT(ms)':<10} {'DRIFT(f)':<9} {'CORR':<7} STATUS"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        meas = "-" if r["measured_sec"] is None else f"{r['measured_sec']:.4f}"
        dms = "-" if r["drift_ms"] is None else f"{r['drift_ms']:+.2f}"
        dfr = "-" if r["drift_frames"] is None else f"{r['drift_frames']:+.2f}"
        corr_s = "-" if r["correlation_score"] is None else f"{r['correlation_score']:.3f}"
        print(f"{r['cut']:<6} {r['line']:<8} {r['expected_sec']:<9.4f} {meas:<9} {dms:<10} {dfr:<9} {corr_s:<7} {r['status']}")

    counts = {
        s: sum(r["status"] == s for r in results)
        for s in ("PASS", "DRIFT_EXCEEDED", "LOW_CONFIDENCE", "MISSING_STEM")
    }
    failed = len(results) - counts["PASS"]
    summary_status = "FAIL" if failed else "PASS"
    print(
        f"SUMMARY: {summary_status}  pass={counts['PASS']} drift={counts['DRIFT_EXCEEDED']} "
        f"low_corr={counts['LOW_CONFIDENCE']} missing={counts['MISSING_STEM']} total={len(results)}"
    )

    report = {
        "tool": "mixcheck align",
        "rig_file": Path(args.rig).name,
        "master_file": master.name,
        "spec": {
            "fps": args.fps,
            "max_drift_frames": args.max_drift_frames,
            "min_corr": args.min_corr,
            "search_window_sec": args.search_window,
            "decode_sample_rate": ALIGN_SAMPLE_RATE,
        },
        "summary": {**counts, "total": len(results), "result": summary_status},
        "lines": results,
    }
    report_path = out / "align-report.json"
    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)
    print(f"wrote {report_path}")
    return 1 if failed else 0


# --------------------------------------------------------------------------- subcommand: rigsync
@dataclass
class RigSyncResult:
    cut: str
    line: str
    perf_file: str
    status: str = "PASS"
    perf_frames: int | None = None
    expected_frames: int = 0
    line_offset_in_plate: int = 0
    max_open: float | None = None
    tail_open: list[float] = field(default_factory=list)
    first_active_frame: int | None = None
    stepped_pair_ratio: float | None = None
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def check_rigsync_row(
    row: RigRow,
    perf_path: Path,
    *,
    max_tail_open: float,
    min_active_open: float,
    forbid_2s: bool,
) -> RigSyncResult:
    res = RigSyncResult(
        cut=row.cut,
        line=row.line,
        perf_file=perf_path.name,
        expected_frames=row.frames,
        line_offset_in_plate=row.line_offset_in_plate,
    )
    if not perf_path.is_file():
        res.status = "MISSING_PERF"
        res.failures.append("MISSING_PERF")
        return res

    try:
        data = json.loads(perf_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        res.status = "FAIL"
        res.failures.append(f"INVALID_PERF_JSON: {exc}")
        return res

    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        res.status = "FAIL"
        res.failures.append("INVALID_PERF_JSON: expected JSON array of frame objects")
        return res

    res.perf_frames = len(data)
    opens = [float(item.get("open", 0.0)) for item in data]

    # 1. Length vs plate/line
    if len(data) < row.frames:
        res.failures.append("PERF_SHORTER_THAN_PLATE")

    first_active: int | None = None
    for idx, val in enumerate(opens):
        if val > 0.2:
            first_active = idx
            break
    res.first_active_frame = first_active

    if row.line_offset_in_plate > 0 and first_active is not None:
        if first_active == 0 or (row.line_offset_in_plate >= 6 and first_active <= 2):
            res.failures.append("MISSING_LEAD_OFFSET")

    # 2. Stuck mouth checks
    res.max_open = round(max(opens), 4) if opens else 0.0
    if res.max_open < min_active_open:
        res.failures.append("STUCK_CLOSED")

    tail = opens[-3:] if opens else []
    res.tail_open = [round(x, 4) for x in tail]
    if tail and all(x > max_tail_open for x in tail):
        res.failures.append("STUCK_OPEN_AT_TAIL")

    # 3. Duplicate / stepped 30fps-in-60fps (on-2s) check
    pair_count = len(opens) // 2
    if pair_count >= 2:
        identical = sum(
            1 for i in range(0, pair_count * 2, 2)
            if abs(opens[i] - opens[i + 1]) <= 1e-6
        )
        ratio = identical / pair_count
        res.stepped_pair_ratio = round(ratio, 4)
        if ratio > 0.90:
            msg = f"STEPPED_2S_DETECTED ({ratio * 100:.1f}% identical even/odd pairs)"
            if forbid_2s:
                res.failures.append("STEPPED_2S_DETECTED")
            else:
                res.notes.append(f"INFO {msg}")

    res.status = "FAIL" if res.failures else "PASS"
    return res


def cmd_rigsync(args: argparse.Namespace) -> int:
    try:
        rig_rows = load_rig(Path(args.rig))
    except ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    perf_dir = Path(args.perf_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    results = [
        check_rigsync_row(
            row,
            perf_dir / args.pattern.format(cut=row.cut, line=row.line),
            max_tail_open=args.max_tail_open,
            min_active_open=args.min_active_open,
            forbid_2s=args.forbid_2s,
        )
        for row in rig_rows
    ]

    hdr = f"{'CUT':<6} {'LINE':<8} {'STATUS':<13} {'FRAMES':<11} {'MAX_OPEN':<9} {'1ST_ACT':<8} DETAIL"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        fr = "-" if r.perf_frames is None else f"{r.perf_frames}/{r.expected_frames}"
        mo = "-" if r.max_open is None else f"{r.max_open:.3f}"
        fa = "-" if r.first_active_frame is None else str(r.first_active_frame)
        detail = ", ".join(r.failures + r.notes)
        print(f"{r.cut:<6} {r.line:<8} {r.status:<13} {fr:<11} {mo:<9} {fa:<8} {detail}")

    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "MISSING_PERF")}
    failed = counts["FAIL"] + counts["MISSING_PERF"]
    summary_status = "FAIL" if failed else "PASS"
    print(
        f"SUMMARY: {summary_status}  pass={counts['PASS']} fail={counts['FAIL']} "
        f"missing={counts['MISSING_PERF']} total={len(results)}"
    )

    report = {
        "tool": "mixcheck rigsync",
        "rig_file": Path(args.rig).name,
        "spec": {
            "fps": args.fps,
            "pattern": args.pattern,
            "max_tail_open": args.max_tail_open,
            "min_active_open": args.min_active_open,
            "forbid_2s": args.forbid_2s,
        },
        "summary": {**counts, "total": len(results), "result": summary_status},
        "rows": [r.__dict__ for r in results],
    }
    report_path = out / "rigsync-report.json"
    with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)
    print(f"wrote {report_path}")
    return 1 if failed else 0


# --------------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mixcheck", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    a = sub.add_parser("audio", help="check master audio spec, duration, loudness, and true peak")
    a.add_argument("--cuts", required=True, help="CUTS.csv cut manifest")
    a.add_argument("--master", required=True, help="master WAV or MOV file")
    a.add_argument("--out", default="mixcheck-out", help="output directory for audio-report.json")
    a.add_argument("--sample-rate", type=int, default=48000, help="expected sample rate Hz (default 48000)")
    a.add_argument("--channels", type=int, default=2, help="expected channel count (default 2)")
    a.add_argument("--target-lufs", type=float, default=-14.0, help="target integrated loudness LUFS (default -14.0)")
    a.add_argument("--lufs-tol", type=float, default=1.5, help="allowed +/- LUFS tolerance (default 1.5)")
    a.add_argument("--max-peak", type=float, default=-1.0, help="maximum allowed true peak dBTP (default -1.0)")
    a.add_argument("--dur-tol-frames", type=float, default=1.0, help="allowed duration delta in frames (default 1)")
    a.set_defaults(func=cmd_audio)

    al = sub.add_parser("align", help="measure dialogue-stem placement drift inside master mix")
    al.add_argument("--rig", required=True, help="RIG.csv dialogue/rig manifest")
    al.add_argument("--master", required=True, help="master WAV or MOV file")
    al.add_argument("--stems-dir", required=True, help="directory containing dry dialogue takes")
    al.add_argument("--out", default="mixcheck-out", help="output directory for align-report.json")
    al.add_argument("--fps", type=float, default=60.0, help="timeline frame rate (default 60)")
    al.add_argument("--max-drift-frames", type=float, default=1.5, help="max allowed drift in frames (default 1.5)")
    al.add_argument("--min-corr", type=float, default=0.35, help="minimum correlation confidence (default 0.35)")
    al.add_argument("--search-window", type=float, default=2.0, help="search window +/- seconds (default 2.0)")
    al.set_defaults(func=cmd_align)

    rs = sub.add_parser("rigsync", help="check raw-performance JSONs against RIG.csv")
    rs.add_argument("--rig", required=True, help="RIG.csv dialogue/rig manifest")
    rs.add_argument("--perf-dir", required=True, help="directory containing <cut>_raw-performance.json files")
    rs.add_argument("--out", default="mixcheck-out", help="output directory for rigsync-report.json")
    rs.add_argument("--fps", type=float, default=60.0, help="timeline frame rate (default 60)")
    rs.add_argument("--pattern", default="{cut}_raw-performance.json", help="performance JSON filename pattern")
    rs.add_argument("--max-tail-open", type=float, default=0.15, help="max allowed open value on final 3 frames")
    rs.add_argument("--min-active-open", type=float, default=0.25, help="min required peak open value")
    rs.add_argument("--forbid-2s", action="store_true", help="fail instead of INFO when stepped 2s pairs > 90%%")
    rs.set_defaults(func=cmd_rigsync)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "fps", 60.0) <= 0:
        print("error: --fps must be > 0", file=sys.stderr)
        return 2
    if getattr(args, "dur_tol_frames", 0.0) < 0:
        print("error: --dur-tol-frames must be >= 0", file=sys.stderr)
        return 2
    if getattr(args, "max_drift_frames", 0.0) < 0 or getattr(args, "search_window", 0.0) < 0:
        print("error: --max-drift-frames and --search-window must be >= 0", file=sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
