#!/usr/bin/env python3
"""WAV loader tests for scripts/rhubarb_cel_rig.py.

Checks that the native RIFF/WAVE reader accepts standard PCM (8/16/24/32-bit),
IEEE float (32/64-bit) and WAVE_FORMAT_EXTENSIBLE files (including 24-bit
extensible files with extra JUNK/LIST/bext/iXML chunks), that 16-bit PCM results
stay bit-identical to the previous stdlib wave reader, and that a 24-bit
extensible dialogue WAV runs end to end through rhubarb_cel_rig.py
--raw-performance-out into mixcheck rigsync.

All WAV fixtures are synthesized in a temp dir; no media is committed.
Run:  python3 -m pytest -q tests/test_wav_loader.py
"""
from __future__ import annotations

import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPTS = REPO / "scripts"
RIG = SCRIPTS / "rhubarb_cel_rig.py"
MIXCHECK = SCRIPTS / "mixcheck.py"
SMOKE = SCRIPTS / "make_lip_sync_smoke_test.py"

SR = 48000
FPS = 60
LEAD = 15
PLATE_FRAMES = 120  # 15 lead + 90 line (1.5 s) + 15 tail

PCM_GUID = bytes.fromhex("0100000000001000800000aa00389b71")
FLOAT_GUID = bytes.fromhex("0300000000001000800000aa00389b71")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


rig = _load("rhubarb_cel_rig_under_test", RIG)


def make_signal(dur: float = 1.5, sr: int = SR, channels: int = 1) -> np.ndarray:
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = 0.25 + 0.75 * np.abs(np.sin(2.0 * np.pi * 2.2 * t))
    sig = 0.35 * env * np.sin(2.0 * np.pi * 220.0 * t)
    if channels == 1:
        return sig[:, None]
    other = 0.5 * env * np.sin(2.0 * np.pi * 330.0 * t)
    return np.stack([sig, other], axis=1)


def encode(samples: np.ndarray, kind: str, bits: int) -> bytes:
    flat = samples.reshape(-1)
    if kind == "pcm":
        if bits == 8:
            return np.clip(np.round(flat * 128.0) + 128.0, 0, 255).astype(np.uint8).tobytes()
        if bits == 16:
            return np.clip(np.round(flat * 32767.0), -32767, 32767).astype("<i2").tobytes()
        if bits == 24:
            v = np.clip(np.round(flat * 8388607.0), -8388607, 8388607).astype(np.int32) & 0xFFFFFF
            out = np.empty((len(v), 3), dtype=np.uint8)
            out[:, 0] = v & 0xFF
            out[:, 1] = (v >> 8) & 0xFF
            out[:, 2] = (v >> 16) & 0xFF
            return out.tobytes()
        if bits == 32:
            return np.clip(np.round(flat * 2147483647.0), -2147483647, 2147483647).astype("<i4").tobytes()
    if kind == "float":
        return flat.astype("<f4" if bits == 32 else "<f8").tobytes()
    raise ValueError((kind, bits))


def _chunk(cid: bytes, body: bytes) -> bytes:
    return cid + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) & 1 else b"")


def write_wav(
    path: Path,
    samples: np.ndarray,
    kind: str = "pcm",
    bits: int = 16,
    extensible: bool = False,
    extra_chunks: tuple[tuple[bytes, bytes], ...] = (),
    sr: int = SR,
) -> None:
    channels = samples.shape[1]
    data = encode(samples, kind, bits)
    tag = 1 if kind == "pcm" else 3
    block_align = channels * ((bits + 7) // 8)
    fmt = struct.pack("<HHIIHH", tag, channels, sr, sr * block_align, block_align, bits)
    if extensible:
        guid = PCM_GUID if kind == "pcm" else FLOAT_GUID
        fmt = struct.pack("<HHIIHH", 0xFFFE, channels, sr, sr * block_align, block_align, bits)
        fmt += struct.pack("<HHI", 22, bits, (1 << channels) - 1) + guid
    body = b"WAVE" + _chunk(b"fmt ", fmt)
    for cid, payload in extra_chunks:
        body += _chunk(cid, payload)
    body += _chunk(b"data", data)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def old_wave_reader(path: Path) -> tuple[np.ndarray, int]:
    """The pre-change reader, reproduced verbatim for bit-identity checks."""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(n)
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw} bytes")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


EXTRA = (
    (b"JUNK", b"\x00" * 28),
    (b"LIST", b"INFOISFT" + struct.pack("<I", 5) + b" Lavf"),
    (b"bext", b"\x00" * 603),  # odd size exercises the RIFF pad byte
    (b"iXML", b"<BWFXML/>"),
)


class WavLoaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="wav-loader-")
        cls.work = Path(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def check_matches_signal(self, path: Path, sig: np.ndarray, tol: float):
        a, sr = rig.read_wav_mono(str(path))
        self.assertEqual(sr, SR)
        mono = sig.mean(axis=1)
        self.assertEqual(len(a), len(mono))
        self.assertEqual(a.dtype, np.float32)
        np.testing.assert_allclose(a, mono, atol=tol)
        ch, info_sr, frames, _bits = rig.read_wav_info(str(path))
        self.assertEqual((ch, info_sr, frames), (sig.shape[1], SR, len(mono)))
        rig.validate_wav(str(path))
        env = rig.envelope(str(path), 90, FPS)
        self.assertEqual(len(env), 90)
        self.assertTrue(np.all(np.isfinite(env)))
        self.assertGreater(float(env.max()), 0.0)
        return a

    def test_16bit_pcm_identical_to_previous_wave_reader(self):
        for channels in (1, 2):
            path = self.work / f"pcm16_{channels}ch.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(channels)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes(encode(make_signal(channels=channels), "pcm", 16))
            new, sr_new = rig.read_wav_mono(str(path))
            old, sr_old = old_wave_reader(path)
            self.assertEqual(sr_new, sr_old)
            self.assertEqual(new.dtype, old.dtype)
            self.assertTrue(np.array_equal(new, old), f"{channels}ch 16-bit PCM drifted from wave reader")
            np.testing.assert_array_equal(rig.envelope(str(path), 90, FPS), self._old_envelope(path, 90, FPS))

    @staticmethod
    def _old_envelope(path: Path, nframes: int, fps: int) -> np.ndarray:
        a, sr = old_wave_reader(path)
        env = []
        half = max(1, sr // 40)
        for i in range(nframes):
            c = int((i + 0.5) / fps * sr)
            seg = a[max(0, c - half): c + half]
            env.append(float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0)
        db = 20.0 * np.log10(np.array(env, dtype=np.float32) + 1e-6)
        e = np.clip((db + 45.0) / 33.0, 0.0, 1.0)
        k = np.hanning(9)
        k /= k.sum()
        return np.convolve(np.pad(e, 4, mode="edge"), k, mode="valid")

    def test_8_and_32bit_pcm_identical_to_previous_wave_reader(self):
        for bits, width in ((8, 1), (32, 4)):
            path = self.work / f"pcm{bits}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(width)
                w.setframerate(SR)
                w.writeframes(encode(make_signal(), "pcm", bits))
            new, _ = rig.read_wav_mono(str(path))
            old, _ = old_wave_reader(path)
            self.assertTrue(np.array_equal(new, old), f"{bits}-bit PCM drifted")

    def test_24bit_pcm(self):
        sig = make_signal()
        path = self.work / "pcm24.wav"
        write_wav(path, sig, "pcm", 24)
        self.check_matches_signal(path, sig, tol=1e-6)

    def test_24bit_extensible_with_extra_chunks(self):
        sig = make_signal()
        path = self.work / "ext24.wav"
        write_wav(path, sig, "pcm", 24, extensible=True, extra_chunks=EXTRA)
        a = self.check_matches_signal(path, sig, tol=1e-6)
        plain = self.work / "pcm24_plain.wav"
        write_wav(plain, sig, "pcm", 24)
        b, _ = rig.read_wav_mono(str(plain))
        self.assertTrue(np.array_equal(a, b), "extensible wrapper changed decoded samples")
        # The stdlib wave module cannot decode this file on any supported Python:
        # <= 3.11 rejects the extensible format tag, and newer versions report a
        # 3-byte sample width that the previous reader did not handle.
        try:
            with wave.open(str(path), "rb") as w:
                self.assertEqual(w.getsampwidth(), 3)
        except wave.Error:
            pass

    def test_24bit_extensible_stereo(self):
        sig = make_signal(channels=2)
        path = self.work / "ext24_stereo.wav"
        write_wav(path, sig, "pcm", 24, extensible=True, extra_chunks=EXTRA[:2])
        self.check_matches_signal(path, sig, tol=1e-6)

    def test_16bit_extensible(self):
        sig = make_signal()
        path = self.work / "ext16.wav"
        write_wav(path, sig, "pcm", 16, extensible=True)
        a = self.check_matches_signal(path, sig, tol=1e-4)
        ref = self.work / "pcm16_ref.wav"
        write_wav(ref, sig, "pcm", 16)
        b, _ = rig.read_wav_mono(str(ref))
        self.assertTrue(np.array_equal(a, b))

    def test_32bit_and_64bit_ieee_float(self):
        sig = make_signal()
        for bits in (32, 64):
            for ext in (False, True):
                path = self.work / f"float{bits}_{'ext' if ext else 'std'}.wav"
                write_wav(path, sig, "float", bits, extensible=ext, extra_chunks=EXTRA if ext else ())
                self.check_matches_signal(path, sig, tol=1e-6)

    def test_rejects_garbage_and_unsupported(self):
        bad = self.work / "bad.wav"
        bad.write_bytes(b"not a wav file at all")
        with self.assertRaises(rig.InputError):
            rig.validate_wav(str(bad))
        adpcm = self.work / "adpcm.wav"
        write_wav(adpcm, make_signal(), "pcm", 16)
        blob = bytearray(adpcm.read_bytes())
        blob[20:22] = struct.pack("<H", 0x0011)  # WAVE_FORMAT_IMA_ADPCM
        adpcm.write_bytes(bytes(blob))
        with self.assertRaises(rig.InputError):
            rig.validate_wav(str(adpcm))
        empty = self.work / "empty.wav"
        write_wav(empty, np.zeros((0, 1)), "pcm", 16)
        with self.assertRaises(rig.InputError):
            rig.validate_wav(str(empty))


class Wav24ExtensibleRigsyncTest(unittest.TestCase):
    """End-to-end: 24-bit extensible WAV -> rhubarb_cel_rig --raw-performance-out -> mixcheck rigsync."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="wav24-rigsync-")
        cls.work = Path(cls._tmp.name)
        smoke = _load("rhubarb_cel_smoke_test", SMOKE)
        import cv2

        cls.cels = cls.work / "cels"
        cls.cels.mkdir()
        cls.base = cls.work / "base.png"
        cv2.imwrite(str(cls.base), smoke.draw_face("closed", blink=False))
        for fname, kind, blink in (
            ("cel_A_press.png", "A", False),
            ("cel_C_mid.png", "C", False),
            ("cel_D_wide.png", "D", False),
            ("cel_F_pursed_quirk.png", "F", False),
            ("cel_blink.png", "closed", True),
        ):
            cv2.imwrite(str(cls.cels / fname), smoke.draw_face(kind, blink=blink))
        cls.wav16 = cls.work / "line16.wav"
        smoke.write_test_wav(cls.wav16, dur=1.5)
        with wave.open(str(cls.wav16), "rb") as w:
            pcm16 = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768.0
        cls.wav24 = cls.work / "line24ext.wav"
        write_wav(cls.wav24, pcm16[:, None], "pcm", 24, extensible=True, extra_chunks=EXTRA)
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

    def render(self, wav: Path, out: Path, raw: Path, extra: list[str] | None = None):
        cmd = [
            sys.executable, str(RIG),
            "--image", str(self.base), "--cels", str(self.cels),
            "--audio", str(wav), "--cues", str(self.cues),
            "--config", str(self.cfg), "--out", str(out),
            "--plate-frames", str(PLATE_FRAMES), "--line-offset-frames", str(LEAD),
            "--no-audio", "--no-performance-json", "--raw-performance-out", str(raw),
        ] + (extra or [])
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_dry_run_accepts_24bit_extensible(self):
        raw = self.work / "dry" / "CUT-06_raw-performance.json"
        res = self.render(self.wav24, self.work / "dry.mp4", raw, ["--dry-run"])
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("DRY RUN OK", res.stdout)
        self.assertFalse(raw.exists())

    def test_24bit_extensible_trace_passes_rigsync_and_matches_16bit(self):
        perf_dir = self.work / "perf"
        raw24 = perf_dir / "CUT-06_raw-performance.json"
        res = self.render(self.wav24, self.work / "ext24.mp4", raw24)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(raw24.is_file())

        rig_csv = self.work / "RIG.csv"
        rig_csv.write_text(
            "cut,line,dry_take,plate_start,line_start,line_offset_in_plate,frames\n"
            f"CUT-06,LINE-001,line24ext.wav,0,{LEAD},{LEAD},{PLATE_FRAMES}\n",
            encoding="utf-8",
        )
        chk = _run_mixcheck(rig_csv, perf_dir, self.work / "rigsync-out")
        self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
        self.assertIn("SUMMARY: PASS", chk.stdout)

        raw16 = self.work / "perf16" / "CUT-06_raw-performance.json"
        res16 = self.render(self.wav16, self.work / "pcm16.mp4", raw16)
        self.assertEqual(res16.returncode, 0, res16.stdout + res16.stderr)
        t24 = json.loads(raw24.read_text(encoding="utf-8"))
        t16 = json.loads(raw16.read_text(encoding="utf-8"))
        self.assertEqual(len(t24), PLATE_FRAMES)
        o24 = np.array([f["open"] for f in t24])
        o16 = np.array([f["open"] for f in t16])
        np.testing.assert_allclose(o24, o16, atol=1e-3)


def _run_mixcheck(rig_csv: Path, perf_dir: Path, out: Path):
    return subprocess.run([
        sys.executable, str(MIXCHECK), "rigsync",
        "--rig", str(rig_csv), "--perf-dir", str(perf_dir), "--out", str(out),
    ], capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
