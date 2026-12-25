#!/usr/bin/env python3
"""
Movie Machine - deterministic episode assembly.

Builds an episode MP4 from:
  * a Markdown shot list (12-column shot tables, see templates/SHOT-LIST-TEMPLATE.md)
  * a folder of shot clips named <ShotID>.mp4 (missing clips become slate cards)
  * an AUDIO-BUS.csv manifest (see templates/AUDIO-BUS-TEMPLATE.csv) with frame-accurate
    dialogue, music, sfx and ambience rows
  * an optional end-credits clip (--credits) or a black credits slot (--credits-seconds)

The same inputs always produce the same timeline. Audio is mixed at 48 kHz, normalized to
-14 LUFS, and true-peak limited with 4x oversampling so the encoded file stays at or below
-1.4 dBTP.

Safe defaults: every external command is an argument list (never shell=True) and runs with a
minimal environment containing only PATH, HOME, TMPDIR and LANG. No network access.

Requires: Python 3.9+, ffmpeg and ffprobe on PATH. No third-party Python libraries.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VERSION = "1.1.0"
SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")
ANTI_CLICK_S = 0.010
AUDIO_BUSES = ("dialogue", "music", "sfx", "ambience")
LIMITER_MODES = ("normalize", "limit-only")


def safe_env() -> Dict[str, str]:
    """Minimal environment for child processes: only PATH, HOME, TMPDIR and LANG."""
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run(cmd: List[str], check: bool = True) -> subprocess.CompletedProcess:
    if not isinstance(cmd, list):
        raise TypeError("commands must be argument lists")
    return subprocess.run(
        cmd,
        check=check,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=safe_env(),
        shell=False,
    )


class BuildError(Exception):
    pass


# ---------------------------------------------------------------- shot list

@dataclasses.dataclass
class Shot:
    shot_id: str
    in_tc: str
    out_tc: str
    length_s: float
    scene: str
    dialogue: str
    lip_sync: str
    transition: str
    start_frame: int = 0
    frames: int = 0


def parse_timecode(tc: str) -> Optional[float]:
    tc = tc.strip()
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", tc)
    if m:
        h = int(m.group(1) or 0)
        return h * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.fullmatch(r"(\d+(?:\.\d+)?)", tc)
    if m:
        return float(m.group(1))
    return None


def parse_shot_list(path: Path) -> List[Shot]:
    shots: List[Shot] = []
    in_table = False
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            in_table = False
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) != 12:
            in_table = False
            continue
        if (cells[0].lower() in ("shot", "shot id", "shot_id") and cells[1].lower() == "in"
                and cells[2].lower() == "out" and ("sec" in cells[3].lower() or "length" in cells[3].lower())):
            in_table = True
            continue
        if all(set(c) <= {"-", ":", " "} and "-" in c for c in cells):
            continue
        if not in_table or not cells[0] or cells[0].startswith("["):
            continue
        num = re.sub(r"[^0-9.]", "", cells[3])
        if not num:
            raise BuildError(f"Shot {cells[0]}: cannot read length '{cells[3]}'")
        shots.append(Shot(cells[0], cells[1], cells[2], float(num), cells[4], cells[9], cells[10], cells[11]))
    if not shots:
        raise BuildError(f"No 12-column shot tables with filled shot rows found in {path.name}")
    ids = [s.shot_id for s in shots]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise BuildError(f"Duplicate shot IDs: {', '.join(dupes)}")
    for s in shots:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", s.shot_id):
            raise BuildError(f"Shot ID '{s.shot_id}' has characters that are not allowed in a file name")
    return shots


# ---------------------------------------------------------------- audio bus

@dataclasses.dataclass
class Row:
    index: int
    row_id: str
    bus: str
    cue_id: str
    snd_id: str
    shot_id: str
    file: str
    in_frame: int
    out_frame: int
    gain_db: float
    fade_in_frames: int
    fade_out_frames: int
    prelap_frames: int
    duck_db: Optional[float]
    duck_attack_ms: Optional[float]
    duck_release_ms: Optional[float]
    loop_or_trim: str
    path: Optional[Path] = None
    src_dur: float = 0.0
    start_frame: int = 0
    window_frames: int = 0
    placed_frames: int = 0
    anti_click_in: bool = False
    anti_click_out: bool = False

    @property
    def is_silence(self) -> bool:
        return (not self.file) or self.loop_or_trim.lower() == "silence" or self.snd_id.upper() == "SILENCE"


def _int(v: Optional[str], default: int = 0) -> int:
    v = (v or "").strip()
    return default if not v else int(float(v))


def _float(v: Optional[str]) -> Optional[float]:
    v = (v or "").strip()
    return None if not v else float(v)


def parse_audio_bus(path: Path) -> List[Row]:
    rows: List[Row] = []
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        needed = {"row_id", "bus", "file", "in_frame", "out_frame"}
        missing = needed - set(reader.fieldnames or [])
        if missing:
            raise BuildError(f"Audio bus is missing columns: {', '.join(sorted(missing))}")
        for i, raw in enumerate(reader, start=1):
            if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
                continue
            bus = (raw.get("bus") or "").strip().lower()
            if bus not in AUDIO_BUSES:
                raise BuildError(f"Audio bus row {i}: unknown bus '{bus}'")
            try:
                rows.append(Row(
                    index=i,
                    row_id=(raw.get("row_id") or f"ROW-{i:04d}").strip(),
                    bus=bus,
                    cue_id=(raw.get("cue_id") or "").strip(),
                    snd_id=(raw.get("snd_or_mus_id") or "").strip(),
                    shot_id=(raw.get("shot_id") or "").strip(),
                    file=(raw.get("file") or "").strip(),
                    in_frame=_int(raw.get("in_frame")),
                    out_frame=_int(raw.get("out_frame")),
                    gain_db=float((raw.get("gain_db") or "0").strip() or 0.0),
                    fade_in_frames=_int(raw.get("fade_in_frames")),
                    fade_out_frames=_int(raw.get("fade_out_frames")),
                    prelap_frames=_int(raw.get("prelap_frames")),
                    duck_db=_float(raw.get("duck_db")),
                    duck_attack_ms=_float(raw.get("duck_attack_ms")),
                    duck_release_ms=_float(raw.get("duck_release_ms")),
                    loop_or_trim=(raw.get("loop_or_trim") or "").strip(),
                ))
            except ValueError as e:
                raise BuildError(f"Audio bus row {i}: bad number ({e})")
    return rows


def resolve_audio(root: Path, rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or re.match(r"^[A-Za-z]:", rel):
        raise BuildError(f"Audio path '{rel}' must be relative and stay inside the audio root")
    full = (root / p).resolve()
    if root.resolve() not in full.parents:
        raise BuildError(f"Audio path '{rel}' escapes the audio root")
    return full


# ---------------------------------------------------------------- probing

def probe(path: Path) -> dict:
    r = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], check=False)
    if r.returncode != 0:
        raise BuildError(f"ffprobe failed on {path.name}: {r.stderr.strip()}")
    return json.loads(r.stdout)


def audio_duration(path: Path) -> float:
    info = probe(path)
    for st in info.get("streams", []):
        if st.get("codec_type") == "audio":
            if st.get("duration"):
                return float(st["duration"])
            return float(info["format"]["duration"])
    raise BuildError(f"{path.name} has no audio stream")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def measure_loudness(path: Path) -> Tuple[float, float]:
    r = run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(path), "-map", "0:a:0",
             "-af", "ebur128=peak=true", "-f", "null", "-"], check=False)
    text = r.stderr
    summary = text[text.rfind("Summary:"):] if "Summary:" in text else text
    mi = re.search(r"I:\s+(-?[\d.]+|-inf)\s+LUFS", summary)
    mp = re.search(r"Peak:\s+(-?[\d.]+|-inf)\s+dBFS", summary)
    if not mi:
        raise BuildError("Could not read loudness measurement")
    i_val = float("-inf") if mi.group(1) == "-inf" else float(mi.group(1))
    tp = float("-inf") if (not mp or mp.group(1) == "-inf") else float(mp.group(1))
    return i_val, tp


def decode_errors(path: Path) -> int:
    r = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "null", "-"], check=False)
    lines = [l for l in r.stderr.splitlines() if l.strip()]
    return len(lines) + (1 if r.returncode != 0 and not lines else 0)


# ---------------------------------------------------------------- plan

@dataclasses.dataclass
class Plan:
    shots: List[Shot]
    rows: List[Row]
    fps: int
    picture_frames: int
    credits_frames: int
    total_frames: int
    clip_for: Dict[str, Optional[Path]]
    warnings: List[str]
    errors: List[str]
    overlaps: List[str]
    overruns: List[str]


def find_clip(clips: Optional[Path], shot_id: str) -> Optional[Path]:
    if clips is None:
        return None
    for ext in (".mp4", ".mov", ".mkv", ".webm"):
        p = clips / f"{shot_id}{ext}"
        if p.is_file():
            return p
    return None


def build_plan(args) -> Plan:
    fps = args.fps
    warnings: List[str] = []
    errors: List[str] = []
    shots = parse_shot_list(args.shots)
    pos = 0
    for s in shots:
        s.frames = int(round(s.length_s * fps))
        if s.frames <= 0:
            errors.append(f"Shot {s.shot_id} has zero length")
        s.start_frame = pos
        tc_in = parse_timecode(s.in_tc)
        if tc_in is not None and abs(tc_in * fps - pos) > 1.0:
            warnings.append(f"Shot {s.shot_id}: In {s.in_tc} does not match the running total ({pos / fps:.3f}s)")
        pos += s.frames
    picture_frames = pos

    credits_frames = 0
    if args.credits:
        info = probe(args.credits)
        v = [st for st in info["streams"] if st.get("codec_type") == "video"]
        if not v:
            raise BuildError("Credits clip has no video stream")
        dur = float(v[0].get("duration") or info["format"]["duration"])
        credits_frames = int(round(dur * fps))
    elif args.credits_seconds > 0:
        credits_frames = int(round(args.credits_seconds * fps))
    total_frames = picture_frames + credits_frames

    clip_for: Dict[str, Optional[Path]] = {}
    for s in shots:
        c = None if args.test else find_clip(args.clips, s.shot_id)
        clip_for[s.shot_id] = c
        if c is None:
            warnings.append(f"Shot {s.shot_id}: no clip found, a slate card will be used")

    rows: List[Row] = []
    if args.audio_manifest:
        rows = parse_audio_bus(args.audio_manifest)
        root = args.audio_root or args.audio_manifest.parent
        shot_by_id = {s.shot_id: s for s in shots}
        for r in rows:
            if r.out_frame <= r.in_frame:
                errors.append(f"{r.row_id}: out_frame must be greater than in_frame")
                continue
            if r.in_frame < 0:
                errors.append(f"{r.row_id}: negative in_frame")
            if r.prelap_frames < 0:
                errors.append(f"{r.row_id}: negative prelap_frames")
            r.window_frames = r.out_frame - r.in_frame
            r.start_frame = max(0, r.in_frame - r.prelap_frames)
            if r.shot_id and r.shot_id not in shot_by_id:
                warnings.append(f"{r.row_id}: shot_id {r.shot_id} is not in the shot list")
            if r.out_frame > total_frames:
                warnings.append(f"{r.row_id}: ends after the episode ({r.out_frame} > {total_frames} frames)")
            if r.is_silence:
                r.placed_frames = r.window_frames
                continue
            try:
                p = resolve_audio(root, r.file)
            except BuildError as e:
                errors.append(f"{r.row_id}: {e}")
                continue
            if not p.is_file():
                errors.append(f"{r.row_id}: audio file not found: {r.file}")
                continue
            r.path = p
            r.src_dur = audio_duration(p)
            src_frames = r.src_dur * fps
            if r.bus == "dialogue":
                # Dialogue plays in full from its start; it is never trimmed to the window.
                r.placed_frames = int(math.ceil(src_frames - 1e-6))
            else:
                r.placed_frames = r.window_frames
                if "loop" not in r.loop_or_trim.lower() and src_frames + 0.5 < r.window_frames:
                    warnings.append(f"{r.row_id}: source is shorter than its window and will be padded with silence")

    overlaps: List[str] = []
    overruns: List[str] = []
    dia = [r for r in rows if r.bus == "dialogue" and not r.is_silence and r.path is not None]
    shot_by_id = {s.shot_id: s for s in shots}
    for r in dia:
        end = r.start_frame + r.placed_frames
        if end > r.out_frame:
            overruns.append(f"{r.row_id}: dialogue ends at frame {end}, after its out_frame {r.out_frame}")
        s = shot_by_id.get(r.shot_id)
        if s and end > s.start_frame + s.frames and r.out_frame <= s.start_frame + s.frames:
            overruns.append(f"{r.row_id}: dialogue runs past the end of shot {s.shot_id}")
    for i in range(len(dia)):
        for j in range(i + 1, len(dia)):
            a, b = dia[i], dia[j]
            a0, a1 = a.start_frame, a.start_frame + a.placed_frames
            b0, b1 = b.start_frame, b.start_frame + b.placed_frames
            if a0 < b1 and b0 < a1:
                overlaps.append(f"{a.row_id} (frames {a0}-{a1}) overlaps {b.row_id} (frames {b0}-{b1})")

    return Plan(shots, rows, fps, picture_frames, credits_frames, total_frames, clip_for,
                warnings, errors, overlaps, overruns)


# ---------------------------------------------------------------- rendering

def slate_clip(shot: Shot, out: Path, w: int, h: int, fps: int, preset: str, crf: int) -> None:
    label = re.sub(r"[^A-Za-z0-9 ._-]", "", shot.shot_id)
    vf = (f"drawtext=text='{label}':fontcolor=white:fontsize={max(24, h // 12)}:"
          f"x=(w-text_w)/2:y=(h-text_h)/2")
    base = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
            "-i", f"color=c=0x101820:s={w}x{h}:r={fps}", "-frames:v", str(shot.frames)]
    tail = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", str(fps),
            "-an", str(out)]
    r = run(base + ["-vf", vf] + tail, check=False)
    if r.returncode != 0:  # ffmpeg built without drawtext: plain card
        run(base + tail)


def normalize_clip(src: Path, frames: int, out: Path, w: int, h: int, fps: int, preset: str, crf: int,
                   upscale: str) -> None:
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags={upscale},"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps},"
          f"tpad=stop_mode=clone:stop_duration=60,trim=end_frame={frames},setpts=PTS-STARTPTS,format=yuv420p")
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-vf", vf, "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", str(fps),
         "-an", str(out)])


def black_clip(frames: int, out: Path, w: int, h: int, fps: int, preset: str, crf: int) -> None:
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={fps}",
         "-frames:v", str(frames), "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
         "-pix_fmt", "yuv420p", "-r", str(fps), "-an", str(out)])


def concat_list_line(p: Path) -> str:
    return "file '" + str(p.resolve()).replace("'", "'\\''") + "'"


def render_picture(plan: Plan, args, tmp: Path, preset: str) -> Tuple[Path, List[str]]:
    fps, w, h = plan.fps, args.width, args.height
    parts: List[Path] = []
    notes: List[str] = []
    norm: Dict[int, Path] = {}
    for i, s in enumerate(plan.shots):
        out = tmp / f"shot_{i:04d}.mp4"
        clip = plan.clip_for[s.shot_id]
        if clip is None:
            slate_clip(s, out, w, h, fps, preset, args.crf)
            notes.append(f"{s.shot_id}: slate card")
        else:
            normalize_clip(clip, s.frames, out, w, h, fps, preset, args.crf, args.upscale_filter)
            notes.append(f"{s.shot_id}: {clip.name}")
        norm[i] = out

    # Group consecutive shots joined by a dissolve.
    groups: List[List[int]] = [[0]]
    for i in range(1, len(plan.shots)):
        if "dissolve" in plan.shots[i - 1].transition.lower():
            groups[-1].append(i)
        else:
            groups.append([i])
    d = args.dissolve_frames
    for gi, g in enumerate(groups):
        if len(g) == 1:
            parts.append(norm[g[0]])
            continue
        # Pad each clip (except the last in the group) by d frames so total length is preserved.
        padded: List[Path] = []
        for k, i in enumerate(g):
            src = norm[i]
            if k < len(g) - 1 and d > 0:
                p = tmp / f"pad_{i:04d}.mp4"
                run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
                     "-vf", f"tpad=stop_mode=clone:stop={d}", "-c:v", "libx264", "-preset", preset,
                     "-crf", str(args.crf), "-pix_fmt", "yuv420p", "-r", str(fps), "-an", str(p)])
                src = p
            padded.append(src)
        inputs: List[str] = []
        for p in padded:
            inputs += ["-i", str(p)]
        filters = []
        prev = "[0:v]"
        cum = 0
        for k in range(1, len(padded)):
            cum += plan.shots[g[k - 1]].frames
            out_lbl = f"[x{k}]"
            filters.append(f"{prev}[{k}:v]xfade=transition=fade:duration={d / fps:.6f}:offset={cum / fps:.6f}{out_lbl}")
            prev = out_lbl
        gout = tmp / f"group_{gi:04d}.mp4"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + inputs + ["-filter_complex", ";".join(filters),
             "-map", prev, "-c:v", "libx264", "-preset", preset, "-crf", str(args.crf), "-pix_fmt", "yuv420p",
             "-r", str(fps), "-an", str(gout)])
        parts.append(gout)

    if plan.credits_frames > 0:
        c = tmp / "credits.mp4"
        if args.credits:
            normalize_clip(args.credits, plan.credits_frames, c, w, h, fps, preset, args.crf, args.upscale_filter)
        else:
            black_clip(plan.credits_frames, c, w, h, fps, preset, args.crf)
        parts.append(c)

    if plan.shots and "fade to black" in plan.shots[-1].transition.lower() and args.fade_frames > 0:
        last = parts[-2] if plan.credits_frames > 0 else parts[-1]
        lf = plan.shots[-1].frames / fps
        fd = min(args.fade_frames / fps, lf)
        faded = tmp / "last_faded.mp4"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(last),
             "-vf", f"fade=t=out:st={lf - fd:.6f}:d={fd:.6f}:color=black", "-c:v", "libx264", "-preset", preset,
             "-crf", str(args.crf), "-pix_fmt", "yuv420p", "-r", str(fps), "-an", str(faded)])
        parts[parts.index(last)] = faded

    lst = tmp / "concat.txt"
    lst.write_text("\n".join(concat_list_line(p) for p in parts) + "\n", encoding="utf-8")
    master = tmp / "video_master.mp4"
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c", "copy", "-an", str(master)])
    return master, notes


# ---------------------------------------------------------------- audio

def volume_expr_for_duck(intervals: List[Tuple[float, float]], duck_db: float, atk: float, rel: float) -> str:
    g = 10 ** (-abs(duck_db) / 20.0)
    expr = "1"
    for a, b in reversed(intervals):
        a0 = max(0.0, a - atk)
        b1 = b + rel
        seg = (f"if(lt(t,{a:.4f}),1-{1 - g:.6f}*(t-{a0:.4f})/{max(atk, 1e-3):.4f},"
               f"if(lt(t,{b:.4f}),{g:.6f},"
               f"{g:.6f}+{1 - g:.6f}*(t-{b:.4f})/{max(rel, 1e-3):.4f}))")
        expr = f"if(between(t,{a0:.4f},{b1:.4f}),{seg},{expr})"
    return expr


def prepare_row(r: Row, plan: Plan, args, tmp: Path, dialogue_iv: List[Tuple[float, float]],
                total_s: float) -> Optional[Path]:
    fps = plan.fps
    if r.is_silence or r.path is None:
        return None
    start_s = r.start_frame / fps
    window_s = r.window_frames / fps
    chain: List[str] = ["aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"]
    inputs = ["-i", str(r.path)]

    if r.bus == "dialogue":
        length_s = r.src_dur
    else:
        length_s = window_s
        lt = r.loop_or_trim.lower()
        if "loop" in lt and r.src_dur < window_s:
            inputs = ["-stream_loop", "-1", "-i", str(r.path)]
        chain.append(f"atrim=duration={window_s:.6f}")
        chain.append(f"apad=whole_dur={window_s:.6f}")

    if r.gain_db:
        chain.append(f"volume={r.gain_db:.3f}dB")

    fin = r.fade_in_frames / fps
    fout = r.fade_out_frames / fps
    if r.bus in ("sfx", "ambience"):
        if r.fade_in_frames == 0 and length_s > ANTI_CLICK_S:
            fin = ANTI_CLICK_S
            r.anti_click_in = True
        if r.fade_out_frames == 0 and length_s > ANTI_CLICK_S:
            fout = ANTI_CLICK_S
            r.anti_click_out = True
    if fin > 0:
        chain.append(f"afade=t=in:st=0:d={min(fin, length_s):.6f}")
    if fout > 0 and length_s > fout:
        chain.append(f"afade=t=out:st={length_s - fout:.6f}:d={fout:.6f}")

    if r.bus != "dialogue" and r.duck_db and abs(r.duck_db) > 0 and dialogue_iv:
        end_s = start_s + length_s
        local = [(max(0.0, max(ds, start_s) - start_s), min(length_s, min(de, end_s) - start_s))
                 for ds, de in dialogue_iv if de > start_s and ds < end_s]
        if local:
            atk = (r.duck_attack_ms if r.duck_attack_ms is not None else args.duck_attack_ms) / 1000.0
            rel = (r.duck_release_ms if r.duck_release_ms is not None else args.duck_release_ms) / 1000.0
            chain.append(f"volume='{volume_expr_for_duck(local, r.duck_db, atk, rel)}':eval=frame")

    out = tmp / f"row_{r.index:04d}.wav"
    run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + inputs + ["-af", ",".join(chain), "-ar", "48000",
         "-ac", "2", "-c:a", "pcm_f32le", str(out)])
    return out


def render_audio(plan: Plan, args, tmp: Path) -> Tuple[Path, dict]:
    fps = plan.fps
    total_s = plan.total_frames / fps
    stats = {"rows": len(plan.rows), "placed": 0, "silence": 0, "anti_click": 0}
    dialogue_iv: List[Tuple[float, float]] = []
    for r in plan.rows:
        if r.bus == "dialogue" and not r.is_silence and r.path is not None:
            dialogue_iv.append((r.start_frame / fps, (r.start_frame + r.placed_frames) / fps))

    prepared: List[Tuple[Row, Path]] = []
    # Dialogue first so intervals are known; ducking uses dialogue_iv computed above.
    for r in plan.rows:
        if r.is_silence:
            stats["silence"] += 1
            continue
        p = prepare_row(r, plan, args, tmp, dialogue_iv, total_s)
        if p is not None:
            prepared.append((r, p))
            stats["placed"] += 1
            if r.anti_click_in or r.anti_click_out:
                stats["anti_click"] += 1

    mix = tmp / "mix.wav"
    if not prepared:
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
             "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{total_s:.6f}", "-c:a", "pcm_f32le", str(mix)])
        return mix, stats

    inputs: List[str] = []
    filters: List[str] = []
    labels: List[str] = []
    for k, (r, p) in enumerate(prepared):
        inputs += ["-i", str(p)]
        delay_samples = int(round(r.start_frame / fps * 48000))
        filters.append(f"[{k}:a]adelay={delay_samples}S:all=1[d{k}]")
        labels.append(f"[d{k}]")
    filters.append(f"{''.join(labels)}amix=inputs={len(prepared)}:normalize=0:dropout_transition=0,"
                   f"apad=whole_dur={total_s:.6f},atrim=duration={total_s:.6f}[mix]")
    run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + inputs + ["-filter_complex", ";".join(filters),
         "-map", "[mix]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_f32le", str(mix)])
    return mix, stats


def loudnorm_two_pass(src: Path, dst: Path, target_i: float, target_tp: float) -> None:
    r = run(["ffmpeg", "-nostdin", "-v", "info", "-i", str(src),
             "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA=11:print_format=json", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        raise BuildError("loudnorm measurement failed")
    j = json.loads(m.group(0))
    if j["input_i"] in ("-inf", "inf"):
        shutil.copyfile(src, dst)
        return
    af = (f"loudnorm=I={target_i}:TP={target_tp}:LRA=11:measured_I={j['input_i']}:measured_TP={j['input_tp']}:"
          f"measured_LRA={j['input_lra']}:measured_thresh={j['input_thresh']}:offset={j['target_offset']}:linear=true")
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-af", af, "-ar", "48000", "-ac", "2",
         "-c:a", "pcm_f32le", str(dst)])


def mux_limited(video: Path, audio: Path, out: Path, gain_db: float, ceiling_db: float, preset: str,
                crf: int, audio_kbps: int, frames: int) -> None:
    limit_lin = 10 ** (ceiling_db / 20.0)
    af = (f"volume={gain_db:.3f}dB,aresample=192000,"
          f"alimiter=limit={limit_lin:.6f}:attack=5:release=50:level=disabled,"
          f"aresample=48000")
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-i", str(audio),
         "-map", "0:v:0", "-map", "1:a:0", "-af", af, "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ar", "48000", "-movflags", "+faststart", str(out)])


def master_loudness(video: Path, mix: Path, out: Path, args, tmp: Path, frames: int,
                    audio_kbps: int = 192) -> List[str]:
    log: List[str] = []
    mode = getattr(args, "limiter_mode", "normalize") or "normalize"
    if mode not in LIMITER_MODES:
        raise BuildError(f"Unknown --limiter-mode '{mode}' (normalize or limit-only)")
    ceiling = args.target_tp - 0.4  # headroom for AAC inter-sample overshoot
    if mode == "limit-only":
        # Non-normalizing path: true-peak limit only. LUFS is measured, not rewritten.
        source = mix
        gain = 0.0
        log.append("limiter_mode=limit-only (alimiter level=disabled; no loudnorm gain staging)")
        for attempt in range(1, 7):
            mux_limited(video, source, out, gain, ceiling, args.preset or "medium", args.crf, audio_kbps, frames)
            oi, otp = measure_loudness(out)
            log.append(f"pass {attempt}: gain {gain:+.2f} dB, ceiling {ceiling:.2f} dB -> {oi:.1f} LUFS / {otp:.1f} dBTP")
            if otp <= args.target_tp:
                break
            ceiling -= max(0.3, otp - args.target_tp + 0.1)
        return log
    normed = tmp / "mix_norm.wav"
    loudnorm_two_pass(mix, normed, args.target_lufs, args.target_tp - 0.6)
    i_val, _ = measure_loudness(normed)
    gain = 0.0 if math.isinf(i_val) else args.target_lufs - i_val
    for attempt in range(1, 7):
        mux_limited(video, normed, out, gain, ceiling, args.preset or "medium", args.crf, audio_kbps, frames)
        oi, otp = measure_loudness(out)
        log.append(f"pass {attempt}: gain {gain:+.2f} dB, ceiling {ceiling:.2f} dB -> {oi:.1f} LUFS / {otp:.1f} dBTP")
        ok_i = math.isinf(oi) or abs(oi - args.target_lufs) <= 0.5
        ok_tp = otp <= args.target_tp
        if ok_i and ok_tp:
            break
        if not ok_tp:
            ceiling -= max(0.3, otp - args.target_tp + 0.1)
        if not ok_i and not math.isinf(oi):
            gain += args.target_lufs - oi
    return log


# ---------------------------------------------------------------- report

def fmt_runtime(frames: int, fps: int) -> str:
    s = frames / fps
    return f"{int(s // 60)}:{s % 60:06.3f}"


def write_json_report(path: Path, plan: Plan, args, result: dict, ok: bool,
                      frames: int, integrated: float, true_peak: float, decode_err: int) -> None:
    """Optional QA receipt JSON. Additive; default Markdown report is unchanged."""
    limiter_mode = getattr(args, "limiter_mode", "normalize") or "normalize"
    lufs_tol = 1.5 if limiter_mode == "limit-only" else 0.5
    ok_lufs = math.isinf(integrated) or abs(integrated - args.target_lufs) <= lufs_tol
    payload = {
        "schema": "omm.qa_receipt.v1",
        "engine_version": VERSION,
        "output": args.out.name,
        "sha256": result.get("SHA-256"),
        "render_profile": getattr(args, "profile", None),
        "limiter_mode": limiter_mode,
        "width": args.width,
        "height": args.height,
        "fps": plan.fps,
        "target_lufs": args.target_lufs,
        "target_tp": args.target_tp,
        "overall_pass": ok,
        "checks": {
            "frames": {"pass": frames == plan.total_frames, "expected": plan.total_frames, "actual": frames},
            "loudness": {"pass": ok_lufs, "target": args.target_lufs, "actual": integrated, "tolerance": lufs_tol},
            "true_peak": {"pass": true_peak <= args.target_tp, "ceiling": args.target_tp, "actual": true_peak},
            "decode_errors": {"pass": decode_err == 0, "actual": decode_err},
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_report(path: Path, plan: Plan, args, result: dict) -> None:
    L = []
    L.append(f"# Build report: {args.out.name}")
    L.append("")
    L.append(f"Movie Machine assembly script version {VERSION}.")
    if getattr(args, "profile", None):
        L.append(f"Render profile: `{args.profile}` (limiter_mode={getattr(args, 'limiter_mode', 'normalize')}).")
    L.append("")
    L.append("| Check | Result |")
    L.append("|---|---|")
    for k, v in result.items():
        L.append(f"| {k} | {v} |")
    L.append("")
    L.append("## Shots")
    L.append("")
    L.append("| Shot | Start frame | Frames | Source |")
    L.append("|---|---|---|---|")
    for s in plan.shots:
        c = plan.clip_for[s.shot_id]
        L.append(f"| {s.shot_id} | {s.start_frame} | {s.frames} | {c.name if c else 'slate card'} |")
    if plan.rows:
        L.append("")
        L.append("## Audio rows")
        L.append("")
        L.append("| Row | Bus | Start frame | Placed frames | Anti-click |")
        L.append("|---|---|---|---|---|")
        for r in plan.rows:
            ac = "in+out" if (r.anti_click_in and r.anti_click_out) else ("out" if r.anti_click_out else ("in" if r.anti_click_in else ""))
            L.append(f"| {r.row_id} | {r.bus}{' (silence)' if r.is_silence else ''} | {r.start_frame} | {r.placed_frames} | {ac} |")
    L.append("")
    L.append("## Dialogue checks")
    L.append("")
    L.append(f"- Cross-shot / pairwise dialogue overlaps: {len(plan.overlaps)}")
    for o in plan.overlaps:
        L.append(f"  - {o}")
    L.append(f"- Dialogue overruns past out_frame or shot end: {len(plan.overruns)}")
    for o in plan.overruns:
        L.append(f"  - {o}")
    if plan.warnings:
        L.append("")
        L.append("## Warnings")
        L.append("")
        for w in plan.warnings:
            L.append(f"- {w}")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- main

def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Movie Machine deterministic episode assembly.")
    p.add_argument("--shots", required=True, type=Path, help="Markdown shot list.")
    p.add_argument("--clips", type=Path, default=None, help="Folder of shot clips named <ShotID>.mp4.")
    p.add_argument("--audio-manifest", type=Path, default=None, help="AUDIO-BUS.csv manifest.")
    p.add_argument("--audio-root", type=Path, default=None, help="Root folder for relative file paths in the manifest (default: the manifest's folder).")
    p.add_argument("--out", required=True, type=Path, help="Output MP4 path.")
    p.add_argument("--report", type=Path, default=None, help="Build report path (default: <out>-report.md).")
    p.add_argument("--credits", type=Path, default=None, help="Optional end-credits clip appended after the last shot.")
    p.add_argument("--credits-seconds", type=float, default=0.0, help="Black end-credits slot in seconds when no --credits clip is given (default: 0).")
    p.add_argument("--test", action="store_true", help="Use slate cards for every shot.")
    p.add_argument("--dry-run", action="store_true", help="Parse and check inputs, print the plan, write nothing.")
    p.add_argument("--strict-dialogue", action="store_true", help="Fail if dialogue overlaps or overruns are found.")
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--fps", type=int, default=24)
    p.add_argument("--dissolve-frames", type=int, default=12)
    p.add_argument("--fade-frames", type=int, default=12)
    p.add_argument("--duck-attack-ms", type=float, default=150.0)
    p.add_argument("--duck-release-ms", type=float, default=400.0)
    p.add_argument("--upscale-filter", default="lanczos")
    p.add_argument("--target-lufs", type=float, default=-14.0)
    p.add_argument("--target-tp", type=float, default=-1.4)
    p.add_argument("--limiter-mode", choices=list(LIMITER_MODES), default="normalize",
                   help="normalize: two-pass loudnorm then true-peak limit (default). "
                        "limit-only: non-normalizing alimiter (opt-in; used by iteration_720p24).")
    p.add_argument("--profile", default=None,
                   help="Optional named render profile from templates/RENDER-PROFILES.json "
                        "(or --profile-file). Explicit --width/--height/--fps/--target-lufs/"
                        "--target-tp/--limiter-mode flags override the profile. Default behavior "
                        "with no --profile is unchanged (1920x1080 @ 24 fps, -14 LUFS, -1.4 dBTP).")
    p.add_argument("--profile-file", type=Path, default=None,
                   help="Optional RENDER-PROFILES.json (default: templates/RENDER-PROFILES.json).")
    p.add_argument("--json-report", type=Path, default=None,
                   help="Optional QA receipt JSON (omm.qa_receipt.v1). Not written during --dry-run.")
    p.add_argument("--preset", default=None, help="x264 preset (default: medium).")
    p.add_argument("--crf", type=int, default=18)
    p.add_argument("--phone-copy", type=Path, default=None, help="Optional smaller 540p copy for phones.")
    p.add_argument("--keep-temp", action="store_true")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    args = build_arg_parser().parse_args(argv)
    if getattr(args, "profile", None):
        scripts_dir = Path(__file__).resolve().parent
        sys.path.insert(0, str(scripts_dir))
        try:
            import omm_manifest as om
            profiles = om.load_profiles_file(args.profile_file)
            om.apply_profile_to_namespace(args, argv_list, profiles)
        except Exception as e:
            print(f"ERROR: render profile: {e}", file=sys.stderr)
            return 2
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool, path=safe_env().get("PATH")) is None:
            print(f"ERROR: {tool} not found on PATH", file=sys.stderr)
            return 2
    try:
        plan = build_plan(args)
    except BuildError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    fps = plan.fps
    print(f"Shots: {len(plan.shots)}  Picture: {plan.picture_frames} frames  Credits: {plan.credits_frames} frames  "
          f"Total: {plan.total_frames} frames ({fmt_runtime(plan.total_frames, fps)}) at {fps} fps")
    print(f"Audio rows: {len(plan.rows)}")
    for w in plan.warnings:
        print(f"WARNING: {w}")
    for o in plan.overlaps:
        print(f"DIALOGUE OVERLAP: {o}")
    for o in plan.overruns:
        print(f"DIALOGUE OVERRUN: {o}")
    for e in plan.errors:
        print(f"ERROR: {e}")
    if plan.errors:
        return 2
    if args.strict_dialogue and (plan.overlaps or plan.overruns):
        print("ERROR: dialogue overlap or overrun found (--strict-dialogue)", file=sys.stderr)
        return 3
    if args.dry_run:
        print("Dry run: inputs checked, nothing written.")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="moviemachine-"))
    try:
        video, _ = render_picture(plan, args, tmp, args.preset or "medium")
        mix, astats = render_audio(plan, args, tmp)
        llog = master_loudness(video, mix, args.out, args, tmp, plan.total_frames)

        info = probe(args.out)
        v = [st for st in info["streams"] if st.get("codec_type") == "video"][0]
        cnt = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                   "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(args.out)]).stdout.strip()
        frames = int(cnt or 0)
        oi, otp = measure_loudness(args.out)
        derr = decode_errors(args.out)
        result = {
            "Resolution": f"{v['width']}x{v['height']}",
            "Frame rate": v.get("r_frame_rate"),
            "Frames": f"{frames} (expected {plan.total_frames})",
            "Runtime": fmt_runtime(frames, fps),
            "Integrated loudness": f"{oi:.1f} LUFS (target {args.target_lufs})",
            "True peak": f"{otp:.1f} dBTP (ceiling {args.target_tp})",
            "Decode errors": derr,
            "Audio rows placed": f"{astats['placed']} of {astats['rows']} ({astats['silence']} intentional silence)",
            "Anti-click fades applied": astats["anti_click"],
            "Dialogue overlaps": len(plan.overlaps),
            "Dialogue overruns": len(plan.overruns),
            "SHA-256": sha256(args.out),
        }
        for line in llog:
            print("Loudness " + line)
        if args.phone_copy:
            tmp2 = tmp / "phone_src"
            tmp2.mkdir()
            small_v = tmp / "phone_video.mp4"
            run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-vf", "scale=960:540:flags=lanczos",
                 "-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p", "-an", str(small_v)])
            args.phone_copy.parent.mkdir(parents=True, exist_ok=True)
            master_loudness(small_v, mix, args.phone_copy, args, tmp2, plan.total_frames, audio_kbps=96)
            pi, ptp = measure_loudness(args.phone_copy)
            result["Phone copy"] = f"{args.phone_copy.name}: {pi:.1f} LUFS / {ptp:.1f} dBTP, {decode_errors(args.phone_copy)} decode errors"

        report = args.report or args.out.with_name(args.out.stem + "-report.md")
        write_report(report, plan, args, result)
        for k, val in result.items():
            print(f"{k}: {val}")
        limiter_mode = getattr(args, "limiter_mode", "normalize") or "normalize"
        lufs_tol = 1.5 if limiter_mode == "limit-only" else 0.5
        ok_lufs = math.isinf(oi) or abs(oi - args.target_lufs) <= lufs_tol
        ok = (frames == plan.total_frames and derr == 0 and otp <= args.target_tp and ok_lufs)
        if getattr(args, "json_report", None):
            write_json_report(args.json_report, plan, args, result, ok, frames, oi, otp, derr)
        print("BUILD OK" if ok else "BUILD FINISHED WITH CHECK FAILURES")
        return 0 if ok else 4
    except (BuildError, subprocess.CalledProcessError) as e:
        msg = e.stderr if isinstance(e, subprocess.CalledProcessError) else str(e)
        print(f"ERROR: {msg}", file=sys.stderr)
        return 2
    finally:
        if args.keep_temp:
            print(f"Temp folder kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
