#!/usr/bin/env python3
"""platecheck: 4K60 plate validator and cut-boundary contact-sheet CLI.

Subcommands:
  validate  Check plates against CUTS.csv (size, 60/1 CFR, time base, pix_fmt,
            frame count, audio streams). Writes SHA256SUMS.txt and report.json.
  boundary  Build a labeled frame-step contact sheet across a cut boundary.

Requires Python 3.10+, ffprobe/ffmpeg on PATH. `boundary` also requires Pillow.
Every external command is an argument list (never shell=True) with a minimal
environment containing only PATH, HOME, TMPDIR and LANG. No network access.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")
REQUIRED_COLUMNS = ["cut", "in_frame", "out_frame", "frames", "fps"]
EXPECTED_HEADER = [
    "cut", "source", "in_tc", "out_tc", "in_frame", "out_frame", "frames",
    "fps", "pipeline", "camera", "blocking", "sheets", "dialogue",
]


class CutsError(Exception):
    """Raised for an unreadable or malformed CUTS.csv."""


@dataclass
class Cut:
    cut: str
    in_frame: int
    out_frame: int
    frames: int
    fps: Fraction
    row: int


# --------------------------------------------------------------------------- CUTS.csv
def load_cuts(path: Path) -> list[Cut]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = [h.strip() for h in (reader.fieldnames or [])]
            missing = [c for c in REQUIRED_COLUMNS if c not in header]
            if missing:
                raise CutsError(
                    f"{path.name}: missing required column(s): {', '.join(missing)}. "
                    f"Expected header: {','.join(EXPECTED_HEADER)}"
                )
            cuts: list[Cut] = []
            for lineno, raw in enumerate(reader, start=2):
                row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k is not None}
                if not any(row.values()):
                    continue
                try:
                    c = Cut(
                        cut=row["cut"],
                        in_frame=int(row["in_frame"]),
                        out_frame=int(row["out_frame"]),
                        frames=int(row["frames"]),
                        fps=Fraction(row["fps"]),
                        row=lineno,
                    )
                except (ValueError, ZeroDivisionError) as exc:
                    raise CutsError(f"{path.name} line {lineno}: bad numeric value ({exc})") from None
                if not c.cut:
                    raise CutsError(f"{path.name} line {lineno}: empty cut ID")
                cuts.append(c)
    except FileNotFoundError:
        raise CutsError(f"cuts file not found: {path}") from None
    if not cuts:
        raise CutsError(f"{path.name}: no cut rows")
    return cuts


def manifest_warnings(cuts: list[Cut]) -> list[str]:
    warns = []
    for c in cuts:
        if c.out_frame - c.in_frame != c.frames:
            warns.append(f"{c.cut}: frames={c.frames} but out_frame-in_frame={c.out_frame - c.in_frame}")
    for a, b in zip(cuts, cuts[1:]):
        if a.out_frame != b.in_frame:
            warns.append(f"{a.cut}->{b.cut}: out_frame {a.out_frame} != next in_frame {b.in_frame}")
    return warns


# --------------------------------------------------------------------------- ffprobe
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


def probe(path: Path) -> dict:
    """Return stream info plus decoded frame count and packet PTS list for v:0."""
    r = _run([
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries",
        "stream=index,codec_type,width,height,r_frame_rate,avg_frame_rate,time_base,pix_fmt,nb_read_frames",
        "-of", "json", str(path),
    ])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip() or "ffprobe failed")
    streams = json.loads(r.stdout or b"{}").get("streams", [])
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    p = _run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "packet=pts", "-of", "csv=p=0", str(path),
    ])
    pts = sorted(int(x) for x in p.stdout.decode().split() if x.strip().lstrip("-").isdigit())
    return {"video": video[0] if video else None, "audio_streams": len(audio), "pts": pts}


def is_cfr(pts: list[int]) -> bool:
    if len(pts) < 3:
        return True
    deltas = {b - a for a, b in zip(pts, pts[1:])}
    return len(deltas) == 1


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- validate
@dataclass
class PlateResult:
    cut: str
    plate: str
    status: str = "PASS"  # PASS | FAIL | MISSING
    checks: dict = field(default_factory=dict)
    failures: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    frame_count: int | None = None
    audio_streams: int | None = None
    sha256: str | None = None


def parse_silent(value: str | None, cuts: list[Cut]) -> set[str]:
    if not value:
        return set()
    if value.strip().lower() == "all":
        return {c.cut for c in cuts}
    return {v.strip() for v in value.split(",") if v.strip()}


def validate_plate(cut: Cut, plate: Path, spec: argparse.Namespace, must_be_silent: bool) -> PlateResult:
    res = PlateResult(cut=cut.cut, plate=plate.name)
    if not plate.is_file():
        res.status = "MISSING"
        res.failures.append("MISSING")
        return res
    try:
        info = probe(plate)
    except RuntimeError as exc:
        res.status = "FAIL"
        res.failures.append(f"PROBE_ERROR: {exc}")
        return res
    v = info["video"]
    if v is None:
        res.status = "FAIL"
        res.failures.append("NO_VIDEO_STREAM")
        return res

    def check(name: str, ok: bool, actual, expected, code: str):
        res.checks[name] = {"ok": ok, "actual": actual, "expected": expected}
        if not ok:
            res.failures.append(code)

    size = f"{v.get('width')}x{v.get('height')}"
    check("size", size == f"{spec.width}x{spec.height}", size, f"{spec.width}x{spec.height}", "WRONG_SIZE")
    exp_fps = Fraction(spec.fps)
    rfr, afr = v.get("r_frame_rate", "0/0"), v.get("avg_frame_rate", "0/0")

    def frac(s: str) -> Fraction | None:
        try:
            return Fraction(s)
        except (ValueError, ZeroDivisionError):
            return None

    check("r_frame_rate", frac(rfr) == exp_fps, rfr, str(exp_fps), "WRONG_FPS")
    check("avg_frame_rate", frac(afr) == exp_fps, afr, str(exp_fps), "WRONG_FPS" if "WRONG_FPS" not in res.failures else "WRONG_AVG_FPS")
    cfr = is_cfr(info["pts"]) and frac(rfr) == frac(afr)
    check("cfr", cfr, "CFR" if cfr else "VFR", "CFR", "VARIABLE_FRAME_RATE")
    check("time_base", v.get("time_base") == spec.time_base, v.get("time_base"), spec.time_base, "WRONG_TIME_BASE")
    check("pix_fmt", v.get("pix_fmt") == spec.pix_fmt, v.get("pix_fmt"), spec.pix_fmt, "WRONG_PIX_FMT")

    try:
        n = int(v.get("nb_read_frames"))
    except (TypeError, ValueError):
        n = None
    res.frame_count = n
    if n is None:
        check("frames", False, None, cut.frames, "FRAME_COUNT_UNKNOWN")
    elif n < cut.frames:
        check("frames", False, n, cut.frames, "TOO_SHORT")
    elif n > cut.frames:
        res.checks["frames"] = {"ok": True, "actual": n, "expected": cut.frames}
        res.notes.append(f"LONGER_THAN_CUT +{n - cut.frames}")
    else:
        res.checks["frames"] = {"ok": True, "actual": n, "expected": cut.frames}

    res.audio_streams = info["audio_streams"]
    if must_be_silent:
        check("audio", info["audio_streams"] == 0, info["audio_streams"], 0, "AUDIO_ON_SILENT_PLATE")
    elif info["audio_streams"]:
        res.notes.append(f"INFO audio_streams={info['audio_streams']}")

    res.sha256 = sha256_file(plate)
    res.failures = list(dict.fromkeys(res.failures))
    res.status = "FAIL" if res.failures else "PASS"
    return res


def plate_path(plates: Path, pattern: str, cut: str) -> Path:
    return plates / pattern.format(cut=cut)


def cmd_validate(args: argparse.Namespace) -> int:
    require_tools("ffprobe")
    try:
        cuts = load_cuts(Path(args.cuts))
    except CutsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    plates = Path(args.plates)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    silent = parse_silent(args.silent, cuts)
    unknown_silent = sorted(silent - {c.cut for c in cuts})
    warns = manifest_warnings(cuts)
    if unknown_silent:
        warns.append(f"--silent names unknown cut(s): {', '.join(unknown_silent)}")

    results = [validate_plate(c, plate_path(plates, args.pattern, c.cut), args, c.cut in silent) for c in cuts]

    hdr = f"{'CUT':<6} {'PLATE':<14} {'STATUS':<8} {'SIZE':<10} {'FPS':<8} {'TB':<9} {'PIXFMT':<9} {'FRAMES':<11} {'AUD':<4} DETAIL"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        g = lambda k: str(r.checks.get(k, {}).get("actual", "-"))  # noqa: E731
        frames = "-" if r.frame_count is None else f"{r.frame_count}/{r.checks.get('frames', {}).get('expected', '-')}"
        detail = ", ".join(r.failures + r.notes)
        print(f"{r.cut:<6} {r.plate:<14} {r.status:<8} {g('size'):<10} {g('r_frame_rate'):<8} {g('time_base'):<9} "
              f"{g('pix_fmt'):<9} {frames:<11} {('-' if r.audio_streams is None else r.audio_streams)!s:<4} {detail}")
    counts = {s: sum(r.status == s for r in results) for s in ("PASS", "FAIL", "MISSING")}
    failed = counts["FAIL"] + counts["MISSING"]
    for w in warns:
        print(f"WARNING: {w}")
    print(f"SUMMARY: {'FAIL' if failed else 'PASS'}  pass={counts['PASS']} fail={counts['FAIL']} "
          f"missing={counts['MISSING']} total={len(results)}")

    with open(out / "SHA256SUMS.txt", "w", encoding="utf-8", newline="\n") as fh:
        for r in results:
            if r.sha256:
                fh.write(f"{r.sha256}  {r.plate}\n")
    report = {
        "tool": "platecheck validate",
        "cuts_file": Path(args.cuts).name,
        "spec": {"width": args.width, "height": args.height, "fps": args.fps,
                 "time_base": args.time_base, "pix_fmt": args.pix_fmt},
        "silent": sorted(silent),
        "warnings": warns,
        "summary": {**counts, "total": len(results), "result": "FAIL" if failed else "PASS"},
        "plates": [r.__dict__ for r in results],
    }
    with open(out / "report.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)
    print(f"wrote {out / 'SHA256SUMS.txt'} and {out / 'report.json'}")
    return 1 if failed else 0


# --------------------------------------------------------------------------- boundary
def count_frames(path: Path) -> int:
    info = probe(path)
    v = info["video"]
    if v is None:
        raise RuntimeError(f"{path.name}: no video stream")
    return int(v.get("nb_read_frames"))


def extract_frames(path: Path, start: int, count: int, tile_width: int | None) -> tuple[list[bytes], int, int]:
    """Decode frames [start, start+count) by decoded frame number. Returns raw RGB24 frames."""
    if count <= 0:
        return [], 0, 0
    v = probe(path)["video"]
    w, h = int(v["width"]), int(v["height"])
    vf = f"select=between(n\\,{start}\\,{start + count - 1})"
    if tile_width and tile_width != w:
        oh = max(2, round(h * tile_width / w / 2) * 2)
        vf += f",scale={tile_width}:{oh}:flags=area"
        w, h = tile_width, oh
    r = _run([
        "ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0",
        "-vf", vf, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip())
    size = w * h * 3
    data = r.stdout
    return [data[i:i + size] for i in range(0, len(data) - size + 1, size)], w, h


def parse_pair(s: str) -> tuple[str, str]:
    parts = s.split(":")
    if len(parts) != 2 or not all(parts):
        raise argparse.ArgumentTypeError("--pair must look like CUT-01:CUT-02")
    return parts[0], parts[1]


def cmd_boundary(args: argparse.Namespace) -> int:
    require_tools("ffprobe", "ffmpeg")
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("error: boundary needs Pillow (pip install Pillow)", file=sys.stderr)
        return 2
    try:
        cuts = load_cuts(Path(args.cuts))
    except CutsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    a_id, b_id = args.pair
    by_id = {c.cut: (i, c) for i, c in enumerate(cuts)}
    for cid in (a_id, b_id):
        if cid not in by_id:
            print(f"error: cut {cid} not in {Path(args.cuts).name}", file=sys.stderr)
            return 2
    (ia, ca), (ib, cb) = by_id[a_id], by_id[b_id]
    warnings = []
    if ib != ia + 1:
        warnings.append(f"{b_id} does not directly follow {a_id} in {Path(args.cuts).name}")

    plates = Path(args.plates)
    pa, pb = plate_path(plates, args.pattern, a_id), plate_path(plates, args.pattern, b_id)
    for p in (pa, pb):
        if not p.is_file():
            print(f"error: plate MISSING: {p.name}", file=sys.stderr)
            return 1

    na, nb = count_frames(pa), count_frames(pb)
    # Cut A kept window inside plate: [trim_a, trim_a + frames)
    a_end = min(args.trim_a + ca.frames, na)
    a_start = max(args.trim_a, a_end - args.tail)
    if a_end - a_start < args.tail:
        warnings.append(f"{a_id}: asked for {args.tail} tail frames, only {max(0, a_end - a_start)} available")
    b_start = min(args.trim_b, nb)
    b_end = min(b_start + args.head, b_start + cb.frames, nb)
    if b_end - b_start < args.head:
        warnings.append(f"{b_id}: asked for {args.head} head frames, only {b_end - b_start} available")

    fa, w, h = extract_frames(pa, a_start, a_end - a_start, args.tile_width)
    fb, wb, hb = extract_frames(pb, b_start, b_end - b_start, args.tile_width)
    if fa and fb and (w, h) != (wb, hb):
        print(f"error: tile size mismatch {w}x{h} vs {wb}x{hb}", file=sys.stderr)
        return 1
    w, h = (w, h) if fa else (wb, hb)
    if not fa and not fb:
        print("error: no frames extracted", file=sys.stderr)
        return 1

    tiles = []  # (cut_id, plate_index, slice_frame, rgb)
    for k, raw in enumerate(fa):
        idx = a_start + k
        tiles.append((a_id, idx, ca.in_frame + (idx - args.trim_a), raw))
    for k, raw in enumerate(fb):
        idx = b_start + k
        tiles.append((b_id, idx, cb.in_frame + (idx - args.trim_b), raw))

    font = ImageFont.load_default()
    label_h = 28
    gap, divider = 4, 8
    total_w = len(tiles) * w + (len(tiles) - 1) * gap + divider + gap
    sheet = Image.new("RGB", (total_w, h + label_h + 20), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    draw.text((4, 2), f"{a_id} -> {b_id}  tail={len(fa)} head={len(fb)}  trim_a={args.trim_a} trim_b={args.trim_b}",
              fill=(255, 255, 255), font=font)
    x = 0
    y0 = 18
    layout = []
    for n, (cid, idx, sf, raw) in enumerate(tiles):
        if n == len(fa) and fa:
            draw.rectangle([x, y0, x + divider - 1, y0 + h + label_h], fill=(255, 0, 0))
            x += divider + gap
        sheet.paste(Image.frombytes("RGB", (w, h), raw), (x, y0))
        label = f"{cid} f{idx} t{sf}"
        draw.text((x + 2, y0 + h + 2), label, fill=(255, 255, 255), font=font)
        layout.append({"cut": cid, "plate_frame": idx, "slice_frame": sf, "x": x, "y": y0, "w": w, "h": h, "label": label})
        x += w + gap

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    sidecar = out.with_suffix(out.suffix + ".json")
    with open(sidecar, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"pair": [a_id, b_id], "warnings": warnings, "tiles": layout,
                   "plate_frames": {a_id: na, b_id: nb}}, fh, indent=2)
    for wmsg in warnings:
        print(f"WARNING: {wmsg}")
    print(f"wrote {out} ({len(tiles)} tiles: {len(fa)} from {a_id}, {len(fb)} from {b_id}) and {sidecar.name}")
    return 0


# --------------------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="platecheck", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--cuts", required=True, help="CUTS.csv cut manifest")
        p.add_argument("--plates", required=True, help="directory of plates")
        p.add_argument("--pattern", default="{cut}.mp4", help="plate file name pattern (default {cut}.mp4)")

    v = sub.add_parser("validate", help="check plates against CUTS.csv")
    common(v)
    v.add_argument("--out", default="platecheck-out", help="output dir for SHA256SUMS.txt and report.json")
    v.add_argument("--silent", help="comma list of cuts that must have no audio, or 'all'")
    v.add_argument("--width", type=int, default=3840)
    v.add_argument("--height", type=int, default=2160)
    v.add_argument("--fps", default="60/1")
    v.add_argument("--time-base", default="1/60000")
    v.add_argument("--pix-fmt", default="yuv420p")
    v.set_defaults(func=cmd_validate)

    b = sub.add_parser("boundary", help="contact sheet across a cut boundary")
    common(b)
    b.add_argument("--pair", required=True, type=parse_pair, help="A:B, e.g. CUT-01:CUT-02")
    b.add_argument("--tail", type=int, default=6, help="kept frames from end of cut A (default 6)")
    b.add_argument("--head", type=int, default=6, help="kept frames from start of cut B (default 6)")
    b.add_argument("--trim-a", type=int, default=0, help="first kept frame index inside plate A")
    b.add_argument("--trim-b", type=int, default=0, help="first kept frame index inside plate B")
    b.add_argument("--tile-width", type=int, default=480, help="tile width in px (0 = native)")
    b.add_argument("--out", default="boundary.png", help="output .png or .jpg")
    b.set_defaults(func=cmd_boundary)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "tile_width", None) == 0:
        args.tile_width = None
    for name in ("tail", "head", "trim_a", "trim_b"):
        if getattr(args, name, 0) is not None and getattr(args, name, 0) < 0:
            print(f"error: --{name.replace('_', '-')} must be >= 0", file=sys.stderr)
            return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
