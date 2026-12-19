"""Automated tests for scripts/mixcheck.py.

All audio/video/JSON/CSV fixtures are synthetic and generated into a temporary
directory at test time via ffmpeg and Python stdlib. No media is committed.

Run:  python3 -m pytest -q tests/test_mixcheck.py
"""
from __future__ import annotations

import csv
import io
import json
import math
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
import mixcheck  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

CUTS_HEADER = [
    "cut", "source", "in_tc", "out_tc", "in_frame", "out_frame", "frames",
    "fps", "pipeline", "camera", "blocking", "sheets", "dialogue",
]
RIG_HEADER = [
    "cut", "line", "dry_take", "plate_start", "line_start", "line_offset_in_plate", "frames", "notes",
]


def ff(*args: str) -> None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace"))


def write_cuts(path: Path, rows: list[tuple[str, int]], header=CUTS_HEADER) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        pos = 0
        for cut, n in rows:
            full = {
                "cut": cut, "source": "synthetic", "in_tc": "00:00:00:00", "out_tc": "00:00:00:00",
                "in_frame": pos, "out_frame": pos + n, "frames": n, "fps": 60,
                "pipeline": "test", "camera": "static, wide", "blocking": "none",
                "sheets": "-", "dialogue": "\"quoted, comma\"",
            }
            w.writerow([full.get(h, "") for h in header])
            pos += n


def write_rig(path: Path, rows: list[dict], header=RIG_HEADER) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for row in rows:
            w.writerow([row.get(h, "") for h in header])


def run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = mixcheck.main(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class ManifestTests(unittest.TestCase):
    def test_cuts_valid_and_extra_columns(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CUTS.csv"
            write_cuts(p, [("CUT-01", 120), ("CUT-02", 60)], header=CUTS_HEADER + ["extra_col"])
            cuts = mixcheck.load_cuts(p)
            self.assertEqual([c.cut for c in cuts], ["CUT-01", "CUT-02"])
            self.assertEqual(sum(c.frames for c in cuts), 180)

    def test_cuts_missing_column(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "CUTS.csv"
            write_cuts(p, [("CUT-01", 60)], header=[h for h in CUTS_HEADER if h != "fps"])
            with self.assertRaises(mixcheck.ManifestError) as cm:
                mixcheck.load_cuts(p)
            self.assertIn("missing required column(s): fps", str(cm.exception))

    def test_rig_valid_and_missing_column(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "RIG.csv"
            write_rig(p, [{
                "cut": "CUT-06", "line": "L01", "dry_take": "l01.wav",
                "plate_start": 0, "line_start": 60, "line_offset_in_plate": 12,
                "frames": 120, "notes": "ok, extra",
            }])
            rows = mixcheck.load_rig(p)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].line_offset_in_plate, 12)

            bad = Path(d) / "BAD_RIG.csv"
            write_rig(bad, [{"cut": "CUT-06"}], header=[h for h in RIG_HEADER if h != "dry_take"])
            with self.assertRaises(mixcheck.ManifestError) as cm:
                mixcheck.load_rig(bad)
            self.assertIn("missing required column(s): dry_take", str(cm.exception))

    def test_repo_rig_and_cuts_templates_load(self):
        root = HERE.parent / "templates"
        cuts = mixcheck.load_cuts(root / "CUTS-TEMPLATE.csv")
        self.assertGreaterEqual(len(cuts), 1)
        rows = mixcheck.load_rig(root / "RIG-TEMPLATE.csv")
        self.assertGreaterEqual(len(rows), 1)

    def test_safe_env_is_minimal(self):
        env = mixcheck.safe_env()
        self.assertTrue(set(env).issubset(mixcheck.SAFE_ENV_KEYS))
        self.assertIn("PATH", env)
        with self.assertRaises(TypeError):
            mixcheck._run("ffprobe")  # type: ignore[arg-type]


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe not found on PATH; skipping media tests")
class AudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.cuts = cls.root / "CUTS.csv"
        # 240 frames @ 60 fps = 4.000 s
        write_cuts(cls.cuts, [("CUT-01", 120), ("CUT-02", 120)])

        # Stereo 1 kHz sine at amplitude 0.20 (~ -14.0 LUFS-I, ~ -14.0 dBTP).
        cls.good_wav = cls.root / "good.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.20*sin(2*PI*1000*t)|0.20*sin(2*PI*1000*t)':s=48000:d=4",
           "-c:a", "pcm_s16le", str(cls.good_wav))

        # Same audio muxed into a MOV with a tiny video stream.
        cls.good_mov = cls.root / "good.mov"
        ff("-f", "lavfi", "-i", "color=c=black:size=64x36:rate=60:duration=4",
           "-i", str(cls.good_wav),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", str(cls.good_mov))

        # Wrong sample rate (44100 Hz)
        cls.bad_sr = cls.root / "bad_sr.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.20*sin(2*PI*1000*t)|0.20*sin(2*PI*1000*t)':s=44100:d=4",
           "-c:a", "pcm_s16le", str(cls.bad_sr))

        # Wrong channel count (mono)
        cls.bad_ch = cls.root / "bad_ch.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.20*sin(2*PI*1000*t)':s=48000:d=4",
           "-c:a", "pcm_s16le", str(cls.bad_ch))

        # Wrong duration (4.10 s -> +6 frames off from 4.00 s)
        cls.bad_dur = cls.root / "bad_dur.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.20*sin(2*PI*1000*t)|0.20*sin(2*PI*1000*t)':s=48000:d=4.1",
           "-c:a", "pcm_s16le", str(cls.bad_dur))

        # Loudness out of range (amplitude 0.04 -> ~ -28 LUFS)
        cls.bad_lufs = cls.root / "bad_lufs.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.04*sin(2*PI*1000*t)|0.04*sin(2*PI*1000*t)':s=48000:d=4",
           "-c:a", "pcm_s16le", str(cls.bad_lufs))

        # True peak exceeded (amplitude 0.98 -> ~ -0.18 dBTP > -1.0 dBTP)
        cls.bad_peak = cls.root / "bad_peak.wav"
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.98*sin(2*PI*1000*t)|0.98*sin(2*PI*1000*t)':s=48000:d=4",
           "-c:a", "pcm_s16le", str(cls.bad_peak))

        # Video-only MOV (no audio stream)
        cls.no_audio = cls.root / "no_audio.mov"
        ff("-f", "lavfi", "-i", "color=c=black:size=64x36:rate=60:duration=4",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.no_audio))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_audio(self, master: Path, name: str, *extra: str):
        out = self.root / f"audio_out_{name}"
        code, so, se = run([
            "audio", "--cuts", str(self.cuts), "--master", str(master),
            "--out", str(out), *extra,
        ])
        rep = json.loads((out / "audio-report.json").read_text()) if (out / "audio-report.json").exists() else None
        return code, so, se, rep

    def test_pass_wav(self):
        code, so, _, rep = self.run_audio(self.good_wav, "pass_wav")
        self.assertEqual(code, 0, so)
        self.assertIn("SUMMARY: PASS", so)
        self.assertEqual(rep["status"], "PASS")
        self.assertEqual(rep["failures"], [])

    def test_pass_mov(self):
        code, so, _, rep = self.run_audio(self.good_mov, "pass_mov")
        self.assertEqual(code, 0, so)
        self.assertEqual(rep["status"], "PASS")

    def test_wrong_sample_rate(self):
        code, _, _, rep = self.run_audio(self.bad_sr, "sr")
        self.assertEqual(code, 1)
        self.assertIn("WRONG_SAMPLE_RATE", rep["failures"])

    def test_wrong_channels(self):
        code, _, _, rep = self.run_audio(self.bad_ch, "ch")
        self.assertEqual(code, 1)
        self.assertIn("WRONG_CHANNELS", rep["failures"])

    def test_duration_mismatch(self):
        code, _, _, rep = self.run_audio(self.bad_dur, "dur")
        self.assertEqual(code, 1)
        self.assertIn("DURATION_MISMATCH", rep["failures"])
        self.assertGreater(abs(rep["checks"]["duration"]["delta_frames"]), 1.0)

    def test_loudness_out_of_range(self):
        code, _, _, rep = self.run_audio(self.bad_lufs, "lufs")
        self.assertEqual(code, 1)
        self.assertIn("LOUDNESS_OUT_OF_RANGE", rep["failures"])

    def test_true_peak_exceeded(self):
        code, _, _, rep = self.run_audio(self.bad_peak, "peak")
        self.assertEqual(code, 1)
        self.assertIn("TRUE_PEAK_EXCEEDED", rep["failures"])

    def test_no_audio_stream(self):
        code, _, _, rep = self.run_audio(self.no_audio, "no_audio")
        self.assertEqual(code, 1)
        self.assertIn("NO_AUDIO_STREAM", rep["failures"])

    def test_missing_master(self):
        code, _, _, rep = self.run_audio(self.root / "nonexistent.wav", "missing")
        self.assertEqual(code, 1)
        self.assertIn("MISSING_MASTER", rep["failures"])

    def test_malformed_cuts_exit_2(self):
        bad = self.root / "bad_cuts.csv"
        write_cuts(bad, [("CUT-01", 60)], header=[h for h in CUTS_HEADER if h != "frames"])
        code, _, se = run(["audio", "--cuts", str(bad), "--master", str(self.good_wav),
                           "--out", str(self.root / "bad_cuts_out")])
        self.assertEqual(code, 2)
        self.assertIn("missing required column(s): frames", se)


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe not found on PATH; skipping media tests")
class AlignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.stems = cls.root / "stems"
        cls.stems.mkdir()

        # Three distinct speech-like modulated chirp stems (1.0 s each, mono 48 kHz)
        cls.stem1 = cls.stems / "line1.wav"
        cls.stem2 = cls.stems / "line2.wav"
        cls.stem_unmatched = cls.stems / "unmatched.wav"

        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.4*sin(2*PI*(220+180*t)*t)*(0.5+0.5*sin(2*PI*5*t))':s=48000:d=1.0",
           "-c:a", "pcm_s16le", str(cls.stem1))
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.4*sin(2*PI*(520-210*t)*t)*(0.5+0.5*cos(2*PI*7*t))':s=48000:d=1.0",
           "-c:a", "pcm_s16le", str(cls.stem2))
        ff("-f", "lavfi", "-i",
           "aevalsrc=exprs='0.4*sin(2*PI*(910+120*t)*t)*(0.5+0.5*sin(2*PI*11*t))':s=48000:d=1.0",
           "-c:a", "pcm_s16le", str(cls.stem_unmatched))

        # Build a 6.0 s stereo master mix with quiet pink-like bed + stem1 at 1.000 s + stem2 at 3.600 s
        cls.master = cls.root / "master.wav"
        ff(
            "-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.015:r=48000:d=6.0",
            "-i", str(cls.stem1),
            "-i", str(cls.stem2),
            "-filter_complex",
            "[1:a]adelay=1000|1000[s1];"
            "[2:a]adelay=3600|3600[s2];"
            "[0:a][s1][s2]amix=inputs=3:duration=first:normalize=0,pan=stereo|c0=c0|c1=c0[out]",
            "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s16le", str(cls.master),
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_align(self, rig_rows: list[dict], name: str, *extra: str):
        rig = self.root / f"rig_{name}.csv"
        write_rig(rig, rig_rows)
        out = self.root / f"align_out_{name}"
        code, so, se = run([
            "align", "--rig", str(rig), "--master", str(self.master),
            "--stems-dir", str(self.stems), "--out", str(out), *extra,
        ])
        rep = json.loads((out / "align-report.json").read_text()) if (out / "align-report.json").exists() else None
        return code, so, se, rep

    def test_exact_placement_passes(self):
        code, so, _, rep = self.run_align([
            {"cut": "CUT-06", "line": "L01", "dry_take": "line1.wav",
             "plate_start": 0, "line_start": 60, "line_offset_in_plate": 60, "frames": 120},
            {"cut": "CUT-07", "line": "L02", "dry_take": "line2.wav",
             "plate_start": 180, "line_start": 216, "line_offset_in_plate": 36, "frames": 120},
        ], "pass")
        self.assertEqual(code, 0, so)
        self.assertEqual(rep["summary"]["result"], "PASS")
        for line in rep["lines"]:
            self.assertEqual(line["status"], "PASS")
            self.assertAlmostEqual(line["drift_frames"], 0.0, delta=0.25)
            self.assertGreater(line["correlation_score"], 0.7)

    def test_late_and_early_drift_detected(self):
        # stem1 is at 1.000 s (frame 60). Declare line_start=54 -> measured +6 frames (+100 ms) late.
        # stem2 is at 3.600 s (frame 216). Declare line_start=221 -> measured -5 frames (-83.3 ms) early.
        code, so, _, rep = self.run_align([
            {"cut": "CUT-06", "line": "L01", "dry_take": "line1.wav",
             "plate_start": 0, "line_start": 54, "line_offset_in_plate": 54, "frames": 120},
            {"cut": "CUT-07", "line": "L02", "dry_take": "line2.wav",
             "plate_start": 180, "line_start": 221, "line_offset_in_plate": 41, "frames": 120},
        ], "drift")
        self.assertEqual(code, 1, so)
        l1, l2 = rep["lines"]
        self.assertEqual(l1["status"], "DRIFT_EXCEEDED")
        self.assertAlmostEqual(l1["drift_frames"], 6.0, delta=0.3)
        self.assertEqual(l2["status"], "DRIFT_EXCEEDED")
        self.assertAlmostEqual(l2["drift_frames"], -5.0, delta=0.3)

    def test_low_confidence_unmatched_stem(self):
        code, _, _, rep = self.run_align([
            {"cut": "CUT-09", "line": "L03", "dry_take": "unmatched.wav",
             "plate_start": 0, "line_start": 120, "line_offset_in_plate": 0, "frames": 90},
        ], "low_corr")
        self.assertEqual(code, 1)
        self.assertEqual(rep["lines"][0]["status"], "LOW_CONFIDENCE")

    def test_missing_stem(self):
        code, _, _, rep = self.run_align([
            {"cut": "CUT-09", "line": "L04", "dry_take": "does_not_exist.wav",
             "plate_start": 0, "line_start": 60, "line_offset_in_plate": 0, "frames": 90},
        ], "missing")
        self.assertEqual(code, 1)
        self.assertEqual(rep["lines"][0]["status"], "MISSING_STEM")


class RigSyncTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.perf = self.root / "perf"
        self.perf.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write_perf(self, name: str, opens: list[float]) -> None:
        payload = [
            {"frame": i, "t": round(i / 60.0, 6), "cue": "A" if v > 0.2 else "X", "open": v}
            for i, v in enumerate(opens)
        ]
        (self.perf / name).write_text(json.dumps(payload), encoding="utf-8")

    def run_rigsync(self, rig_rows: list[dict], name: str, *extra: str):
        rig = self.root / f"rig_{name}.csv"
        write_rig(rig, rig_rows)
        out = self.root / f"rigsync_out_{name}"
        code, so, se = run([
            "rigsync", "--rig", str(rig), "--perf-dir", str(self.perf),
            "--out", str(out), *extra,
        ])
        rep = json.loads((out / "rigsync-report.json").read_text()) if (out / "rigsync-report.json").exists() else None
        return code, so, se, rep

    def _smooth_curve(self, total: int, lead: int, tail: int = 6) -> list[float]:
        opens = []
        active_len = max(1, total - lead - tail)
        for i in range(total):
            if i < lead or i >= total - tail:
                opens.append(0.0)
            else:
                phase = (i - lead) / active_len
                opens.append(round(0.15 + 0.7 * abs(math.sin(phase * math.pi * 3)), 4))
        return opens

    def test_pass_healthy_60fps_perf(self):
        self.write_perf("CUT-06_raw-performance.json", self._smooth_curve(60, lead=12, tail=6))
        code, so, _, rep = self.run_rigsync([{
            "cut": "CUT-06", "line": "L01", "dry_take": "l01.wav",
            "plate_start": 0, "line_start": 12, "line_offset_in_plate": 12, "frames": 60,
        }], "pass")
        self.assertEqual(code, 0, so)
        self.assertEqual(rep["summary"]["result"], "PASS")
        self.assertEqual(rep["rows"][0]["failures"], [])
        self.assertEqual(rep["rows"][0]["notes"], [])

    def test_perf_shorter_than_plate(self):
        self.write_perf("CUT-06_raw-performance.json", self._smooth_curve(40, lead=0, tail=6))
        code, _, _, rep = self.run_rigsync([{
            "cut": "CUT-06", "line": "L01", "dry_take": "l01.wav",
            "plate_start": 0, "line_start": 0, "line_offset_in_plate": 0, "frames": 60,
        }], "short")
        self.assertEqual(code, 1)
        self.assertIn("PERF_SHORTER_THAN_PLATE", rep["rows"][0]["failures"])

    def test_missing_lead_offset(self):
        # line_offset_in_plate=15, but mouth opens (>0.2) right at frame 0.
        opens = [0.65] + self._smooth_curve(59, lead=0, tail=6)
        self.write_perf("CUT-06_raw-performance.json", opens)
        code, _, _, rep = self.run_rigsync([{
            "cut": "CUT-06", "line": "L01", "dry_take": "l01.wav",
            "plate_start": 100, "line_start": 115, "line_offset_in_plate": 15, "frames": 60,
        }], "lead")
        self.assertEqual(code, 1)
        self.assertIn("MISSING_LEAD_OFFSET", rep["rows"][0]["failures"])

    def test_stuck_closed(self):
        self.write_perf("CUT-07_raw-performance.json", [0.05] * 60)
        code, _, _, rep = self.run_rigsync([{
            "cut": "CUT-07", "line": "L02", "dry_take": "l02.wav",
            "plate_start": 0, "line_start": 0, "line_offset_in_plate": 0, "frames": 60,
        }], "closed")
        self.assertEqual(code, 1)
        self.assertIn("STUCK_CLOSED", rep["rows"][0]["failures"])

    def test_stuck_open_at_tail(self):
        opens = self._smooth_curve(57, lead=0, tail=0) + [0.45, 0.45, 0.45]
        self.write_perf("CUT-09_raw-performance.json", opens)
        code, _, _, rep = self.run_rigsync([{
            "cut": "CUT-09", "line": "L03", "dry_take": "l03.wav",
            "plate_start": 0, "line_start": 0, "line_offset_in_plate": 0, "frames": 60,
        }], "tail")
        self.assertEqual(code, 1)
        self.assertIn("STUCK_OPEN_AT_TAIL", rep["rows"][0]["failures"])

    def test_stepped_2s_info_and_forbid(self):
        half = self._smooth_curve(30, lead=4, tail=3)
        stepped = [v for v in half for _ in range(2)]  # 60 frames, 100% identical even/odd pairs
        self.write_perf("CUT-06_raw-performance.json", stepped)
        row = [{
            "cut": "CUT-06", "line": "L01", "dry_take": "l01.wav",
            "plate_start": 0, "line_start": 8, "line_offset_in_plate": 8, "frames": 60,
        }]
        code, so, _, rep = self.run_rigsync(row, "stepped_info")
        self.assertEqual(code, 0, so)
        self.assertTrue(any("STEPPED_2S_DETECTED" in n for n in rep["rows"][0]["notes"]))

        code2, _, _, rep2 = self.run_rigsync(row, "stepped_forbid", "--forbid-2s")
        self.assertEqual(code2, 1)
        self.assertIn("STEPPED_2S_DETECTED", rep2["rows"][0]["failures"])

    def test_missing_perf_no_crash(self):
        code, _, _, rep = self.run_rigsync([{
            "cut": "CUT-99", "line": "L99", "dry_take": "l99.wav",
            "plate_start": 0, "line_start": 0, "line_offset_in_plate": 0, "frames": 60,
        }], "missing_perf")
        self.assertEqual(code, 1)
        self.assertEqual(rep["rows"][0]["status"], "MISSING_PERF")


if __name__ == "__main__":
    unittest.main(verbosity=2)
