"""Automated tests for scripts/platecheck.py.

All fixtures are tiny synthetic clips generated with ffmpeg (testsrc2 / color+geq)
into a temporary directory at test time. Nothing is committed.

Run:  python3 -m pytest -q tests/test_platecheck.py
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import platecheck  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

W, H = 64, 36
SPEC = ["--width", str(W), "--height", str(H)]
HEADER = platecheck.EXPECTED_HEADER


def ff(*args: str) -> None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace"))


def make_plate(path: Path, frames: int, *, size=f"{W}x{H}", rate=60, pix_fmt="yuv420p",
               timescale=60000, audio=False, vfr=False, src="testsrc2") -> None:
    if src == "testsrc2":
        lavfi = f"testsrc2=size={size}:rate={rate}"
    else:  # flat gray whose limited-range luma encodes the frame number: Y = 16 + 8*N
        lavfi = f"color=c=black:size={size}:rate={rate},format=yuv444p,geq=lum='16+8*N':cb=128:cr=128"
    args = ["-f", "lavfi", "-i", lavfi]
    if audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono"]
    args += ["-frames:v", str(frames), "-map", "0:v"]
    if audio:
        args += ["-map", "1:a", "-c:a", "aac", "-shortest"]
    vf = []
    if vfr:
        # every 4th frame is followed by a one-frame gap -> uneven PTS deltas
        vf.append("setpts='(N+floor(N/4))/(60*TB)'")
        args += ["-fps_mode", "vfr"]
    if vf:
        args += ["-vf", ",".join(vf)]
    args += ["-c:v", "libx264", "-pix_fmt", pix_fmt, "-video_track_timescale", str(timescale)]
    if src != "testsrc2":
        args += ["-qp", "0"]
    ff(*args, str(path))


def write_cuts(path: Path, rows: list[tuple[str, int]], header=HEADER) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        pos = 0
        for cut, n in rows:
            full = {
                "cut": cut, "source": "synthetic", "in_tc": "00:00:00:00", "out_tc": "00:00:00:00",
                "in_frame": pos, "out_frame": pos + n, "frames": n, "fps": 60,
                "pipeline": "test", "camera": "static, wide", "blocking": "none, test",
                "sheets": "-", "dialogue": "\"quoted, with commas\"",
            }
            w.writerow([full.get(h, "") for h in header])
            pos += n


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = platecheck.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


def expected_gray(frame: int) -> float:
    """RGB value for limited-range Y = 16 + 8*frame (BT.601 limited -> full)."""
    return 8 * frame * 255 / 219


class CutsCsvTests(unittest.TestCase):
    def test_quoted_fields_and_extra_columns(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CUTS.csv"
            write_cuts(p, [("CUT-01", 120), ("CUT-02", 90)], header=HEADER + ["extra"])
            cuts = platecheck.load_cuts(p)
            self.assertEqual([c.cut for c in cuts], ["CUT-01", "CUT-02"])
            self.assertEqual(cuts[1].in_frame, 120)
            self.assertEqual(platecheck.manifest_warnings(cuts), [])

    def test_missing_column_clear_message(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CUTS.csv"
            write_cuts(p, [("CUT-01", 12)], header=[h for h in HEADER if h != "frames"])
            with self.assertRaises(platecheck.CutsError) as cm:
                platecheck.load_cuts(p)
            self.assertIn("missing required column(s): frames", str(cm.exception))

    def test_repo_cuts_template_loads(self):
        p = HERE.parent / "templates" / "CUTS-TEMPLATE.csv"
        cuts = platecheck.load_cuts(p)
        self.assertGreaterEqual(len(cuts), 1)

    def test_safe_env_is_minimal(self):
        env = platecheck.safe_env()
        self.assertTrue(set(env).issubset(platecheck.SAFE_ENV_KEYS))
        self.assertIn("PATH", env)
        with self.assertRaises(TypeError):
            platecheck._run("ffprobe")  # type: ignore[arg-type]

    def test_slice_expected_total(self):
        counts = [120, 90, 120, 180, 90, 135, 105, 105, 165, 90]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CUTS.csv"
            write_cuts(p, [(f"R{i + 1:02d}", n) for i, n in enumerate(counts)])
            cuts = platecheck.load_cuts(p)
            self.assertEqual(cuts[-1].out_frame, 1200)
            self.assertEqual(platecheck.manifest_warnings(cuts), [])


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe not found on PATH; skipping media tests")
class ValidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.plates = cls.root / "plates"
        cls.plates.mkdir()
        N = 12
        make_plate(cls.plates / "OK1.mp4", N)
        make_plate(cls.plates / "OK2.mp4", N)
        make_plate(cls.plates / "SIZE.mp4", N, size="80x36")
        make_plate(cls.plates / "FPS.mp4", N, rate=30, timescale=60000)
        make_plate(cls.plates / "VFR.mp4", N, vfr=True)
        make_plate(cls.plates / "TB.mp4", N, timescale=90000)
        make_plate(cls.plates / "PIX.mp4", N, pix_fmt="yuv444p")
        make_plate(cls.plates / "SHORT.mp4", N - 3)
        make_plate(cls.plates / "AUD.mp4", N, audio=True)
        make_plate(cls.plates / "LONG.mp4", N + 5)
        cls.N = N

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def validate(self, cuts: list[str], *extra: str):
        csvp = self.root / f"cuts_{'_'.join(cuts)}.csv"
        write_cuts(csvp, [(c, self.N) for c in cuts])
        out = self.root / f"out_{'_'.join(cuts)}_{len(extra)}"
        code, so, se = run(["validate", "--cuts", str(csvp), "--plates", str(self.plates),
                            "--out", str(out), *SPEC, *extra])
        report = json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None
        return code, so, se, report, out

    def plate(self, report, cut):
        return next(p for p in report["plates"] if p["cut"] == cut)

    def test_all_pass(self):
        code, so, _, rep, _ = self.validate(["OK1", "OK2"], "--silent", "all")
        self.assertEqual(code, 0, so)
        self.assertIn("SUMMARY: PASS", so)
        self.assertEqual(rep["summary"]["PASS"], 2)
        self.assertEqual(self.plate(rep, "OK1")["frame_count"], self.N)

    def assert_fails_with(self, cut, failure, *extra):
        code, so, _, rep, _ = self.validate(["OK1", cut], *extra)
        self.assertNotEqual(code, 0, so)
        self.assertIn("SUMMARY: FAIL", so)
        p = self.plate(rep, cut)
        self.assertIn(failure, p["failures"], p)
        self.assertEqual(self.plate(rep, "OK1")["status"], "PASS")

    def test_wrong_size(self):
        self.assert_fails_with("SIZE", "WRONG_SIZE")

    def test_wrong_fps(self):
        self.assert_fails_with("FPS", "WRONG_FPS")

    def test_variable_frame_rate(self):
        self.assert_fails_with("VFR", "VARIABLE_FRAME_RATE")

    def test_wrong_time_base(self):
        self.assert_fails_with("TB", "WRONG_TIME_BASE")

    def test_wrong_pix_fmt(self):
        self.assert_fails_with("PIX", "WRONG_PIX_FMT")

    def test_too_short(self):
        self.assert_fails_with("SHORT", "TOO_SHORT")

    def test_audio_on_silent_plate(self):
        self.assert_fails_with("AUD", "AUDIO_ON_SILENT_PLATE", "--silent", "AUD")

    def test_audio_info_only_without_silent(self):
        code, so, _, rep, _ = self.validate(["AUD"])
        self.assertEqual(code, 0, so)
        self.assertIn("INFO audio_streams=1", self.plate(rep, "AUD")["notes"])

    def test_missing_plate(self):
        code, so, _, rep, _ = self.validate(["OK1", "NOPE"])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.plate(rep, "NOPE")["status"], "MISSING")
        self.assertIn("missing=1", so)

    def test_longer_than_cut(self):
        code, so, _, rep, _ = self.validate(["LONG"])
        self.assertEqual(code, 0, so)
        self.assertIn("LONGER_THAN_CUT +5", self.plate(rep, "LONG")["notes"])

    def test_pattern_option(self):
        shutil.copy(self.plates / "OK1.mp4", self.plates / "plate_PAT_v1.mp4")
        code, so, _, rep, _ = self.validate(["PAT"], "--pattern", "plate_{cut}_v1.mp4")
        self.assertEqual(code, 0, so)
        self.assertEqual(self.plate(rep, "PAT")["plate"], "plate_PAT_v1.mp4")

    def test_malformed_cuts_exits_clearly(self):
        csvp = self.root / "bad.csv"
        write_cuts(csvp, [("OK1", 12)], header=[h for h in HEADER if h != "out_frame"])
        code, _, se = run(["validate", "--cuts", str(csvp), "--plates", str(self.plates),
                           "--out", str(self.root / "bad_out")])
        self.assertEqual(code, 2)
        self.assertIn("missing required column(s): out_frame", se)

    def test_sha256_manifest_matches(self):
        _, _, _, _, out = self.validate(["OK1", "OK2", "NOPE"])
        lines = (out / "SHA256SUMS.txt").read_text().splitlines()
        expected = []
        for name in ("OK1.mp4", "OK2.mp4"):
            expected.append(f"{hashlib.sha256((self.plates / name).read_bytes()).hexdigest()}  {name}")
        self.assertEqual(lines, expected)
        self.assertNotIn("/", "".join(lines))
        self.assertNotIn("\\", "".join(lines))
        sha = shutil.which("sha256sum")
        if sha:  # cross-check with coreutils where available (Ubuntu)
            r = subprocess.run([sha, "-c", str((out / "SHA256SUMS.txt").resolve())],
                               cwd=self.plates, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe not found on PATH; skipping media tests")
@unittest.skipUnless(HAVE_PIL, "Pillow not installed; skipping boundary tests")
class BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PIL import Image  # noqa: F401
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.plates = cls.root / "plates"
        cls.plates.mkdir()
        # Gray plates whose luma = 8 * frame index; A has 4 handle frames after its 20 kept.
        make_plate(cls.plates / "A.mp4", 24, src="gray")
        make_plate(cls.plates / "B.mp4", 20, src="gray")
        make_plate(cls.plates / "C.mp4", 20, src="gray")
        cls.cuts = cls.root / "CUTS.csv"
        write_cuts(cls.cuts, [("A", 20), ("B", 15), ("C", 20)])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def boundary(self, pair, *extra):
        out = self.root / f"strip_{pair.replace(':', '_')}_{len(extra)}_{abs(hash(extra))}.png"
        code, so, se = run(["boundary", "--cuts", str(self.cuts), "--plates", str(self.plates),
                            "--pair", pair, "--tile-width", "0", "--out", str(out), *extra])
        meta = json.loads(Path(str(out) + ".json").read_text()) if code == 0 else None
        return code, so, se, out, meta

    def luma(self, out, tile):
        from PIL import Image
        with Image.open(out) as src:
            im = src.convert("L")
        box = (tile["x"] + 8, tile["y"] + 8, tile["x"] + tile["w"] - 8, tile["y"] + tile["h"] - 8)
        px = im.crop(box).tobytes()
        return sum(px) / len(px)

    def test_default_strip(self):
        code, so, se, out, meta = self.boundary("A:B")
        self.assertEqual(code, 0, so + se)
        self.assertTrue(out.exists())
        tiles = meta["tiles"]
        self.assertEqual(len(tiles), 12)
        self.assertEqual([t["plate_frame"] for t in tiles], list(range(14, 20)) + list(range(0, 6)))
        self.assertEqual([t["slice_frame"] for t in tiles], list(range(14, 26)))
        self.assertEqual(tiles[0]["label"], "A f14 t14")
        self.assertEqual(tiles[6]["label"], "B f0 t20")
        self.assertEqual(meta["warnings"], [])

    def test_frame_indices_by_pixel_value(self):
        code, _, _, out, meta = self.boundary("A:B")
        self.assertEqual(code, 0)
        for t in meta["tiles"]:
            self.assertAlmostEqual(self.luma(out, t), expected_gray(t["plate_frame"]), delta=3, msg=t["label"])

    def test_tiles_match_direct_extraction(self):
        from PIL import Image
        code, _, _, out, meta = self.boundary("A:B")
        self.assertEqual(code, 0)
        with Image.open(out) as src:
            sheet = src.convert("RGB")
        for t in (meta["tiles"][0], meta["tiles"][5], meta["tiles"][6], meta["tiles"][-1]):
            src = self.plates / f"{t['cut']}.mp4"
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(src), "-vf", f"select=eq(n\\,{t['plate_frame']})",
                 "-fps_mode", "passthrough", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                capture_output=True, check=True).stdout
            direct = Image.frombytes("RGB", (W, H), raw)
            tile = sheet.crop((t["x"], t["y"], t["x"] + W, t["y"] + H))
            self.assertEqual(tile.tobytes(), direct.tobytes(), t["label"])

    def test_trims(self):
        code, so, se, out, meta = self.boundary("A:B", "--trim-a", "4", "--trim-b", "3", "--tail", "3", "--head", "2")
        self.assertEqual(code, 0, so + se)
        tiles = meta["tiles"]
        # A kept window inside plate: [4, 24) -> last 3 are 21,22,23. B kept starts at plate frame 3.
        self.assertEqual([t["plate_frame"] for t in tiles], [21, 22, 23, 3, 4])
        self.assertEqual([t["slice_frame"] for t in tiles], [17, 18, 19, 20, 21])
        for t in tiles:
            self.assertAlmostEqual(self.luma(out, t), expected_gray(t["plate_frame"]), delta=3)

    def test_clamp_reports_fewer_frames(self):
        code, so, _, _, meta = self.boundary("A:B", "--trim-b", "17", "--head", "6")
        self.assertEqual(code, 0)
        self.assertEqual(sum(t["cut"] == "B" for t in meta["tiles"]), 3)
        self.assertIn("B: asked for 6 head frames, only 3 available", so)

    def test_non_adjacent_warns(self):
        code, so, _, _, meta = self.boundary("A:C")
        self.assertEqual(code, 0)
        self.assertIn("C does not directly follow A", so)

    def test_jpg_output(self):
        out = self.root / "strip.jpg"
        code, _, _ = run(["boundary", "--cuts", str(self.cuts), "--plates", str(self.plates),
                          "--pair", "B:C", "--out", str(out), "--tile-width", "32"])
        self.assertEqual(code, 0)
        from PIL import Image
        with Image.open(out) as im:
            self.assertEqual(im.format, "JPEG")

    def test_missing_plate(self):
        cuts = self.root / "cuts_missing.csv"
        write_cuts(cuts, [("A", 20), ("ZZ", 10)])
        code, _, se = run(["boundary", "--cuts", str(cuts), "--plates", str(self.plates),
                           "--pair", "A:ZZ", "--out", str(self.root / "x.png")])
        self.assertNotEqual(code, 0)
        self.assertIn("MISSING", se)


if __name__ == "__main__":
    unittest.main(verbosity=2)
