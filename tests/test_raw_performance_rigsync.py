#!/usr/bin/env python3
"""End-to-end test: rhubarb_cel_rig.py --raw-performance-out -> mixcheck rigsync.

Renders the synthetic 5-plate smoke bank (scripts/make_lip_sync_smoke_test.py) with
the new optional --raw-performance-out flag, then feeds the emitted
<cut>_raw-performance.json trace to mixcheck rigsync and checks it passes.
Also checks that existing CLI behaviour (default performance log, dry-run) is
unchanged when the new flag is not used.

Requires numpy, opencv-python, Pillow, and ffmpeg/ffprobe on PATH.
Run:  python3 -m pytest -q tests/test_raw_performance_rigsync.py
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPTS = REPO / "scripts"
RIG = SCRIPTS / "rhubarb_cel_rig.py"
MIXCHECK = SCRIPTS / "mixcheck.py"
SMOKE = SCRIPTS / "make_lip_sync_smoke_test.py"

FPS = 60
LEAD = 15
PLATE_FRAMES = 120  # 15 lead + 90 line (1.5 s) + 15 tail


def _load_smoke():
    spec = importlib.util.spec_from_file_location("rhubarb_cel_smoke_test", SMOKE)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


class RawPerformanceRigsyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="raw-perf-rigsync-")
        cls.work = Path(cls._tmp.name)
        smoke = _load_smoke()
        cls.cels = cls.work / "cels"
        cls.cels.mkdir()
        cls.base = cls.work / "base.png"
        import cv2  # local import: only needed when the test runs

        cv2.imwrite(str(cls.base), smoke.draw_face("closed", blink=False))
        for fname, kind, blink in (
            ("cel_A_press.png", "A", False),
            ("cel_C_mid.png", "C", False),
            ("cel_D_wide.png", "D", False),
            ("cel_F_pursed_quirk.png", "F", False),
            ("cel_blink.png", "closed", True),
        ):
            cv2.imwrite(str(cls.cels / fname), smoke.draw_face(kind, blink=blink))
        cls.wav = cls.work / "line.wav"
        smoke.write_test_wav(cls.wav, dur=1.5)
        cls.cues = cls.work / "cues.json"
        cls.cues.write_text(json.dumps({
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
        }), encoding="utf-8")
        cls.cfg = cls.work / "rig.json"
        cls.cfg.write_text(json.dumps(smoke.make_synthetic_rig_config()), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def rig_args(self, out: Path) -> list[str]:
        return [
            sys.executable, str(RIG),
            "--image", str(self.base), "--cels", str(self.cels),
            "--audio", str(self.wav), "--cues", str(self.cues),
            "--config", str(self.cfg), "--out", str(out),
            "--plate-frames", str(PLATE_FRAMES), "--line-offset-frames", str(LEAD),
            "--no-audio",
        ]

    def test_flag_is_optional_and_default_log_unchanged(self):
        out = self.work / "plain.mp4"
        res = _run(self.rig_args(out))
        self.assertEqual(res.returncode, 0, res.stderr)
        default_log = self.work / "plain-performance.json"
        self.assertTrue(default_log.is_file(), "default <out>-performance.json should still be written")
        self.assertFalse((self.work / "plain_raw-performance.json").exists())
        helptext = _run([sys.executable, str(RIG), "--help"]).stdout
        self.assertIn("--raw-performance-out", helptext)

    def test_dry_run_with_flag_writes_nothing(self):
        raw = self.work / "dry" / "CUT-06_raw-performance.json"
        res = _run(self.rig_args(self.work / "dry.mp4") + ["--raw-performance-out", str(raw), "--dry-run"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(raw.exists())
        self.assertFalse((self.work / "dry.mp4").exists())

    def test_emitted_trace_passes_mixcheck_rigsync(self):
        perf_dir = self.work / "perf"
        raw = perf_dir / "CUT-06_raw-performance.json"
        out = self.work / "trace.mp4"
        res = _run(self.rig_args(out) + [
            "--no-performance-json", "--raw-performance-out", str(raw),
        ])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(raw.is_file(), "raw-performance trace was not written")
        self.assertFalse((self.work / "trace-performance.json").exists(), "--no-performance-json should still skip the default log")

        trace = json.loads(raw.read_text(encoding="utf-8"))
        self.assertIsInstance(trace, list)
        self.assertEqual(len(trace), PLATE_FRAMES)
        for item in trace:
            self.assertIsInstance(item, dict)
            self.assertIn("open", item)
        # Lead offset frames stay closed.
        self.assertTrue(all(float(f["open"]) <= 0.2 for f in trace[:LEAD]))

        rig_csv = self.work / "RIG.csv"
        rig_csv.write_text(
            "cut,line,dry_take,plate_start,line_start,line_offset_in_plate,frames\n"
            f"CUT-06,LINE-001,line.wav,0,{LEAD},{LEAD},{PLATE_FRAMES}\n",
            encoding="utf-8",
        )
        report_dir = self.work / "rigsync-out"
        chk = _run([
            sys.executable, str(MIXCHECK), "rigsync",
            "--rig", str(rig_csv), "--perf-dir", str(perf_dir), "--out", str(report_dir),
        ])
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self.assertIn("SUMMARY: PASS", chk.stdout)
        report = json.loads((report_dir / "rigsync-report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["PASS"], 1)
        self.assertEqual(report["summary"]["MISSING_PERF"], 0)

    def test_raw_trace_matches_default_performance_log(self):
        out = self.work / "both.mp4"
        raw = self.work / "both" / "CUT-07_raw-performance.json"
        res = _run(self.rig_args(out) + ["--raw-performance-out", str(raw)])
        self.assertEqual(res.returncode, 0, res.stderr)
        default_log = json.loads((self.work / "both-performance.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(raw.read_text(encoding="utf-8")), default_log)


if __name__ == "__main__":
    unittest.main()
