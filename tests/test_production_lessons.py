#!/usr/bin/env python3
"""Tests for optional production-lesson manifests, profiles, examples, and gates.

No private media is committed. JSON fixtures are the generic examples and templates.
Run: python3 -m pytest -q tests/test_production_lessons.py
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import build_episode  # noqa: E402
import checksum_bundle  # noqa: E402
import continuity_gate  # noqa: E402
import omm_manifest as om  # noqa: E402
import validate_manifest  # noqa: E402

EXAMPLES = REPO / "examples"
TEMPLATES = REPO / "templates"


def run_mod(fn, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = fn(argv)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class DefaultCompatTests(unittest.TestCase):
    def test_build_episode_defaults_unchanged(self):
        args = build_episode.build_arg_parser().parse_args(
            ["--shots", "SHOT-LIST.md", "--out", "out.mp4"]
        )
        self.assertEqual(args.width, 1920)
        self.assertEqual(args.height, 1080)
        self.assertEqual(args.fps, 24)
        self.assertEqual(args.target_lufs, -14.0)
        self.assertEqual(args.target_tp, -1.4)
        self.assertEqual(args.limiter_mode, "normalize")
        self.assertIsNone(args.profile)
        self.assertIsNone(args.json_report)

    def test_profile_fills_only_when_requested(self):
        argv = ["--shots", "s.md", "--out", "o.mp4", "--profile", "iteration_720p24"]
        args = build_episode.build_arg_parser().parse_args(argv)
        om.apply_profile_to_namespace(args, argv)
        self.assertEqual(args.width, 1280)
        self.assertEqual(args.height, 720)
        self.assertEqual(args.fps, 24)
        self.assertEqual(args.target_lufs, -16.0)
        self.assertEqual(args.target_tp, -1.8)
        self.assertEqual(args.limiter_mode, "limit-only")

    def test_explicit_width_overrides_profile(self):
        argv = ["--shots", "s.md", "--out", "o.mp4", "--profile", "iteration_720p24", "--width", "1920"]
        args = build_episode.build_arg_parser().parse_args(argv)
        om.apply_profile_to_namespace(args, argv)
        self.assertEqual(args.width, 1920)
        self.assertEqual(args.height, 720)

    def test_unknown_profile_raises(self):
        argv = ["--shots", "s.md", "--out", "o.mp4", "--profile", "not-a-profile"]
        args = build_episode.build_arg_parser().parse_args(argv)
        with self.assertRaises(om.ManifestError):
            om.apply_profile_to_namespace(args, argv)

    def test_blank_shot_list_template_has_no_filled_rows(self):
        with self.assertRaises(build_episode.BuildError):
            build_episode.parse_shot_list(TEMPLATES / "SHOT-LIST-TEMPLATE.md")


class ManifestTests(unittest.TestCase):
    def test_repo_templates_and_examples_validate(self):
        code, out, err = run_mod(validate_manifest.main, ["--dir", str(TEMPLATES), "--dir", str(EXAMPLES)])
        self.assertEqual(code, 0, err)
        self.assertIn("OK", out)

    def test_extra_keys_allowed(self):
        data = {
            "schema": "omm.project_manifest.v1",
            "project_id": "P1",
            "title": "Extra",
            "kind": "short_film",
            "maturity": "verified",
            "fps": 24,
            "future_field": {"ok": True},
        }
        om.validate_project(data)

    def test_path_traversal_rejected(self):
        data = {
            "schema": "omm.project_manifest.v1",
            "project_id": "P1",
            "title": "Bad",
            "kind": "short_film",
            "maturity": "verified",
            "fps": 24,
            "shot_list": "../secret.md",
        }
        with self.assertRaises(om.ManifestError):
            om.validate_project(data)

    def test_absolute_path_rejected(self):
        with self.assertRaises(om.ManifestError):
            om.check_rel_path("/tmp/x", "path")
        with self.assertRaises(om.ManifestError):
            om.check_rel_path(r"C:\media\x", "path")

    def test_locked_shot_requires_qa_pass(self):
        bad = {
            "schema": "omm.shot_status.v1",
            "sequence_id": "SEQ-01",
            "shots": [{"shot_id": "SC-01", "status": "locked", "qa_pass": False, "retry_count": 0}],
        }
        with self.assertRaises(om.ManifestError):
            om.validate_shot_status(bad)

    def test_duplicate_canon_ids(self):
        bad = {
            "schema": "omm.canon_registry.v1",
            "registry_version": 1,
            "characters": [
                {"id": "A", "name": "a", "version": 1, "kind": "character"},
                {"id": "A", "name": "b", "version": 1, "kind": "character"},
            ],
        }
        with self.assertRaises(om.ManifestError):
            om.validate_canon(bad)

    def test_call_budget_overrun(self):
        with self.assertRaises(om.ManifestError):
            om.validate_call_budget({
                "schema": "omm.call_budget.v1",
                "max_generation_calls": 2,
                "used_generation_calls": 3,
            })

    def test_turnaround_needs_four_cameras(self):
        with self.assertRaises(om.ManifestError):
            om.validate_turnaround({
                "schema": "omm.turnaround_cameras.v1",
                "asset_id": "VES-1",
                "cameras": [
                    {"name": "a", "location": [0, 0, 0], "rotation": [0, 0, 0]},
                    {"name": "b", "location": [0, 0, 0], "rotation": [0, 0, 0]},
                ],
            })

    def test_skip_non_omm_json_in_dir_scan(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "other.json"
            p.write_text('{"hello": 1}\n', encoding="utf-8")
            code, out, err = run_mod(validate_manifest.main, ["--dir", d])
            self.assertEqual(code, 0, err)
            self.assertIn("SKIP", out)

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            report = Path(d) / "report.json"
            code, out, err = run_mod(
                validate_manifest.main,
                ["--file", str(TEMPLATES / "PROJECT-MANIFEST.example.json"),
                 "--report", str(report), "--dry-run"],
            )
            self.assertEqual(code, 0, err)
            self.assertFalse(report.exists())
            self.assertIn("Dry run", out)


class ContinuityTests(unittest.TestCase):
    def test_proof_slice_gate_passes(self):
        code, out, err = run_mod(continuity_gate.main, [
            "--review", str(EXAMPLES / "02-proof-slice" / "CONTINUITY-REVIEW.json"),
            "--shot-status", str(EXAMPLES / "02-proof-slice" / "SHOT-STATUS.json"),
            "--turnaround", str(EXAMPLES / "02-proof-slice" / "TURNAROUND-CAMERAS.json"),
            "--dry-run",
        ])
        self.assertEqual(code, 0, err)
        self.assertIn("OK", out)

    def test_template_gate_fails_unreviewed(self):
        code, out, err = run_mod(continuity_gate.main, [
            "--review", str(TEMPLATES / "CONTINUITY-REVIEW.example.json"),
            "--dry-run",
        ])
        self.assertEqual(code, 4)
        self.assertIn("GATE FAIL", err)

    def test_unlocked_bible_blocks_parallel(self):
        data = json.loads((TEMPLATES / "CONTINUITY-REVIEW.example.json").read_text(encoding="utf-8"))
        fails = om.continuity_failures(data, require_bible_lock=True)
        self.assertTrue(any("Visual Bible" in f for f in fails))


class ChecksumTests(unittest.TestCase):
    def test_write_verify_and_immutable_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "proj"
            root.mkdir()
            (root / "notes.txt").write_text("hello\n", encoding="utf-8")
            sums = root / "SHA256SUMS.txt"
            code, out, err = run_mod(checksum_bundle.main, [
                "write", "--root", str(root), "--out", str(sums),
            ])
            self.assertEqual(code, 0, err)
            self.assertTrue(sums.is_file())
            code, out, err = run_mod(checksum_bundle.main, [
                "verify", "--root", str(root), "--sums", str(sums),
            ])
            self.assertEqual(code, 0, err)
            arch = Path(d) / "archive"
            code, out, err = run_mod(checksum_bundle.main, [
                "archive", "--root", str(root), "--file", "notes.txt",
                "--archive", str(arch), "--tag", "t1",
            ])
            self.assertEqual(code, 0, err)
            archived = arch / "superseded-t1" / "notes.txt"
            self.assertTrue(archived.is_file())
            (root / "notes.txt").write_text("changed\n", encoding="utf-8")
            code, out, err = run_mod(checksum_bundle.main, [
                "archive", "--root", str(root), "--file", "notes.txt",
                "--archive", str(arch), "--tag", "t1",
            ])
            self.assertEqual(code, 2)
            self.assertIn("Refusing to overwrite", err)

    def test_verify_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            sums = root / "SHA256SUMS.txt"
            checksum_bundle.write_sums(root, sums)
            (root / "a.txt").write_text("b\n", encoding="utf-8")
            fails = checksum_bundle.verify_sums(root, sums)
            self.assertTrue(any("mismatch" in f for f in fails))

    def test_archive_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            arch = root / "archive"
            code, out, err = run_mod(checksum_bundle.main, [
                "archive", "--root", str(root), "--file", "a.txt",
                "--archive", str(arch), "--dry-run",
            ])
            self.assertEqual(code, 0, err)
            self.assertFalse(arch.exists())


class ExampleTests(unittest.TestCase):
    def test_example_shot_lists_parse(self):
        expected = {
            EXAMPLES / "01-talking-avatar" / "SHOT-LIST.md": ["WREN-01"],
            EXAMPLES / "02-proof-slice" / "SHOT-LIST.md": ["HF-01", "HF-02", "HF-03", "HF-04"],
            EXAMPLES / "03-short-film" / "SHOT-LIST.md": ["LS-01", "LS-02", "LS-03", "LS-04", "LS-05", "LS-06"],
            EXAMPLES / "05-feature-length" / "SHOT-LIST.md": ["P01-01", "P01-02"],
            EXAMPLES / "04-episodic" / "E01-first-dust" / "SHOT-LIST.md": ["E01-01", "E01-02", "E01-03"],
            EXAMPLES / "04-episodic" / "E02-stuck-wheel" / "SHOT-LIST.md": ["E02-01", "E02-02"],
            EXAMPLES / "04-episodic" / "E03-sample-cache" / "SHOT-LIST.md": ["E03-01", "E03-02"],
        }
        for path, ids in expected.items():
            shots = build_episode.parse_shot_list(path)
            self.assertEqual([s.shot_id for s in shots], ids, path)

    def test_feature_blueprint_has_54_sequences(self):
        text = (EXAMPLES / "05-feature-length" / "SEQUENCE-BLUEPRINT.md").read_text(encoding="utf-8")
        ids = re.findall(r"^\| (SEQ-\d{2}) \|", text, re.M)
        unique = list(dict.fromkeys(ids))
        self.assertEqual(unique, [f"SEQ-{i:02d}" for i in range(1, 55)])

    def test_audio_bus_templates_still_parse(self):
        rows = build_episode.parse_audio_bus(TEMPLATES / "AUDIO-BUS-TEMPLATE.csv")
        self.assertGreaterEqual(len(rows), 1)
        rows2 = build_episode.parse_audio_bus(EXAMPLES / "02-proof-slice" / "AUDIO-BUS.csv")
        self.assertTrue(any(r.bus == "dialogue" for r in rows2))


class SanitizationTests(unittest.TestCase):
    """Keep the public tree free of private paths, emails, and secrets."""

    SKIP_PARTS = {".git", "__pycache__", ".pytest_cache"}
    EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.(com|org|net|edu|io)\b")
    HOST_PATH = re.compile(r"(/Users/[A-Za-z]|/home/[A-Za-z0-9._-]+/|[A-Z]:\\\\Users\\\\[A-Za-z])")
    SECRET = re.compile(r"(BEGIN (RSA |OPENSSH )?PRIVATE KEY|api[_-]?key\s*=\s*['\"]sk-)", re.I)

    def test_tree_has_no_private_material(self):
        hits = []
        for path in REPO.rglob("*"):
            if not path.is_file():
                continue
            if any(p in self.SKIP_PARTS for p in path.parts):
                continue
            if path.suffix.lower() in {".png", ".jpg", ".mp4", ".wav", ".pyc"}:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            rel = path.relative_to(REPO).as_posix()
            if self.HOST_PATH.search(text):
                hits.append(f"{rel}: host path")
            if self.SECRET.search(text):
                hits.append(f"{rel}: secret-like material")
            for m in self.EMAIL.finditer(text):
                addr = m.group(0).lower()
                if addr.endswith("github.com") or "creativecommons.org" in addr:
                    continue
                if "ffmpeg.org" in addr or "numpy.org" in addr or "opencv.org" in addr:
                    continue
                if addr.endswith("@adventurenlearn") or "adventurenlearn" in addr:
                    continue
                hits.append(f"{rel}: email {addr}")
        self.assertEqual(hits, [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class ProofSliceSmoke(unittest.TestCase):
    def test_iteration_profile_dry_run_on_example_list(self):
        src = EXAMPLES / "02-proof-slice"
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "clips").mkdir()
            cmd = [
                sys.executable, str(SCRIPTS / "build_episode.py"),
                "--shots", str(src / "SHOT-LIST.md"),
                "--clips", str(root / "clips"),
                "--out", str(root / "out.mp4"),
                "--profile", "iteration_720p24",
                "--dry-run",
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertFalse((root / "out.mp4").exists())
            self.assertIn("Dry run", r.stdout)


if __name__ == "__main__":
    unittest.main()
