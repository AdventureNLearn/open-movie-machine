#!/usr/bin/env python3
"""
Rhubarb Cel-Rig Lip-Sync Pipeline (v7, local CPU, 60 fps).

Drives smooth 60 fps lip sync and subtle facial life from an aligned 5-plate
painted cel bank, a base closed-mouth plate, a character geometry/landmark JSON
config, an audio WAV, and Rhubarb mouth cues.

Pipeline overview:
  * Closed -> mid-open mouth arc uses a jaw-guided morph driven by tracked
    lower-lip ridges (no cross-fade double-mouth ghosting).
  * Bidirectional DIS optical-flow morphs (Gaussian-smoothed flow) handle
    same-topology transitions: C <-> D (wide), base <-> F (pursed),
    base <-> A (press), and base <-> blink.
  * Skull pin and nose-bridge lock keep the upper face anchored during mouth
    motion.
  * Rhubarb cues + audio RMS envelope drive critically damped springs at 60 fps.
  * Procedural tongue motion, upper-lip lift/pinch, cheek pads & cheek wall,
    nostril flare, brow quirks, eye glances, under-eye squint, and head motion.

Safe defaults:
  * CPU only; no network calls and no credentials.
  * Every external command (ffmpeg, ffprobe, optional rhubarb) is an explicit
    argument list with shell=False and a minimal env (PATH, HOME, TMPDIR, LANG).
  * Inputs are read-only; --dry-run validates inputs and writes nothing.

Requirements:
  Python 3.9+, numpy, opencv-python (cv2), Pillow (PIL), ffmpeg, ffprobe,
  and optionally the Rhubarb Lip Sync CLI if --cues is omitted.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SAFE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG")

DEFAULT_CEL_FILES = {
    "A": "cel_A_press.png",
    "C": "cel_C_mid.png",
    "D": "cel_D_wide.png",
    "F": "cel_F_pursed_quirk.png",
    "blink": "cel_blink.png",
}

OPEN_T = {
    "X": 0.0,
    "A": 0.0,
    "B": 0.30,
    "G": 0.38,
    "C": 0.65,
    "H": 0.65,
    "E": 0.78,
    "D": 1.0,
    "F": 0.22,
}
PURSE_T = {"F": 1.0, "E": 0.30}
PRESS_T = {"A": 1.0}


def safe_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", os.defpath)
    return env


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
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


def smoothstep(t: Any) -> Any:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def bump(t: float, t0: float, t1: float, attack: float = 0.12, release: float = 0.18) -> float:
    return float(smoothstep((t - t0) / max(attack, 1e-4)) * (1.0 - smoothstep((t - t1) / max(release, 1e-4))))


# RIFF/WAVE format tags and WAVE_FORMAT_EXTENSIBLE sub-format GUIDs.
_WAVE_FORMAT_PCM = 0x0001
_WAVE_FORMAT_IEEE_FLOAT = 0x0003
_WAVE_FORMAT_EXTENSIBLE = 0xFFFE
_KSDATAFORMAT_SUBTYPE_PCM = bytes.fromhex("0100000000001000800000aa00389b71")
_KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = bytes.fromhex("0300000000001000800000aa00389b71")


class WavFormatError(ValueError):
    """Raised when a WAV file cannot be parsed or uses an unsupported sample format."""


def _read_wav_chunks(path: str) -> tuple[bytes, bytes]:
    """Return (fmt chunk body, data chunk body), skipping any other chunks
    (JUNK, LIST, bext, iXML, fact, ...) and honouring RIFF pad bytes."""
    with open(path, "rb") as fh:
        blob = fh.read()
    if len(blob) < 12 or blob[0:4] not in (b"RIFF", b"RF64") or blob[8:12] != b"WAVE":
        raise WavFormatError("file does not start with RIFF/WAVE id")
    fmt: bytes | None = None
    data: bytes | None = None
    ds64_data_size: int | None = None
    pos = 12
    while pos + 8 <= len(blob):
        cid = blob[pos:pos + 4]
        size = int.from_bytes(blob[pos + 4:pos + 8], "little")
        body = pos + 8
        if cid == b"ds64" and body + 16 <= len(blob):
            ds64_data_size = int.from_bytes(blob[body + 8:body + 16], "little")
        if cid == b"data" and size == 0xFFFFFFFF and ds64_data_size is not None:
            size = ds64_data_size
        end = body + size
        if end > len(blob):
            if cid == b"data":
                end = len(blob)  # tolerate a truncated final data chunk
            else:
                raise WavFormatError(f"truncated {cid!r} chunk")
        if cid == b"fmt " and fmt is None:
            fmt = blob[body:end]
        elif cid == b"data" and data is None:
            data = blob[body:end]
        if fmt is not None and data is not None:
            break
        pos = body + size + (size & 1)
    if fmt is None:
        raise WavFormatError("fmt chunk is missing")
    if data is None:
        raise WavFormatError("data chunk is missing")
    return fmt, data


def _parse_wav_fmt(fmt: bytes) -> tuple[int, int, int, int, int]:
    """Return (format tag, channels, sample rate, block align, bits per sample).
    For WAVE_FORMAT_EXTENSIBLE the tag is resolved from the SubFormat GUID."""
    if len(fmt) < 16:
        raise WavFormatError("fmt chunk is too short")
    tag = int.from_bytes(fmt[0:2], "little")
    channels = int.from_bytes(fmt[2:4], "little")
    sr = int.from_bytes(fmt[4:8], "little")
    block_align = int.from_bytes(fmt[12:14], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == _WAVE_FORMAT_EXTENSIBLE:
        if len(fmt) < 40:
            raise WavFormatError("WAVE_FORMAT_EXTENSIBLE fmt chunk is too short")
        sub = fmt[24:40]
        if sub == _KSDATAFORMAT_SUBTYPE_PCM:
            tag = _WAVE_FORMAT_PCM
        elif sub == _KSDATAFORMAT_SUBTYPE_IEEE_FLOAT:
            tag = _WAVE_FORMAT_IEEE_FLOAT
        else:
            raise WavFormatError("unsupported WAVE_FORMAT_EXTENSIBLE sub-format")
    return tag, channels, sr, block_align, bits


def _decode_wav_samples(raw: bytes, tag: int, bits: int) -> np.ndarray:
    """Decode interleaved PCM/float samples to float32 in roughly [-1, 1].
    8/16/32-bit PCM use exactly the scaling the previous wave-module reader used."""
    if tag == _WAVE_FORMAT_PCM:
        if bits == 8:
            return (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        if bits == 16:
            return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if bits == 24:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v >= 0x800000, v - 0x1000000, v)
            return v.astype(np.float32) / 8388608.0
        if bits == 32:
            return np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        raise WavFormatError(f"Unsupported WAV sample width: {bits} bits")
    if tag == _WAVE_FORMAT_IEEE_FLOAT:
        if bits == 32:
            return np.frombuffer(raw, dtype="<f4").astype(np.float32)
        if bits == 64:
            return np.frombuffer(raw, dtype="<f8").astype(np.float32)
        raise WavFormatError(f"Unsupported IEEE float WAV sample width: {bits} bits")
    raise WavFormatError(f"unknown format: {tag}")


def read_wav_info(path: str) -> tuple[int, int, int, int]:
    """Return (channels, sample rate, frames, bits per sample) for a WAV file.

    Accepts WAVE_FORMAT_PCM (8/16/24/32-bit), WAVE_FORMAT_IEEE_FLOAT (32/64-bit)
    and WAVE_FORMAT_EXTENSIBLE wrappers of either. The previous stdlib wave reader
    could not decode 24-bit samples, and on Python <= 3.11 it rejected the
    extensible format tag outright.
    """
    fmt, data = _read_wav_chunks(path)
    tag, channels, sr, block_align, bits = _parse_wav_fmt(fmt)
    if channels < 1 or sr < 1 or bits < 1:
        raise WavFormatError("invalid channel count, sample rate, or sample width")
    frame_bytes = block_align if block_align > 0 else channels * ((bits + 7) // 8)
    _decode_wav_samples(b"", tag, bits)  # validate the sample format early
    return channels, sr, len(data) // frame_bytes, bits


def read_wav_mono(path: str) -> tuple[np.ndarray, int]:
    fmt, data = _read_wav_chunks(path)
    tag, ch, sr, block_align, bits = _parse_wav_fmt(fmt)
    if ch < 1 or sr < 1 or bits < 1:
        raise WavFormatError("invalid channel count, sample rate, or sample width")
    sample_bytes = (bits + 7) // 8
    frame_bytes = block_align if block_align >= ch * sample_bytes else ch * sample_bytes
    frames = len(data) // frame_bytes
    raw = data[: frames * frame_bytes]
    if frame_bytes != ch * sample_bytes:
        # Drop per-frame padding bytes, if any.
        raw = np.frombuffer(raw, dtype=np.uint8).reshape(frames, frame_bytes)[:, : ch * sample_bytes].tobytes()
    a = _decode_wav_samples(raw, tag, bits)
    if ch > 1:
        a = a[: (len(a) // ch) * ch].reshape(-1, ch).mean(axis=1)
    return a, sr


def envelope(path: str, nframes: int, fps: int) -> np.ndarray:
    a, sr = read_wav_mono(path)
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


def cue_at(cues: list[dict[str, Any]], t: float) -> str:
    for c in cues:
        if float(c["start"]) <= t < float(c["end"]):
            return str(c["value"])
    return "X"


def spring(target: np.ndarray, tau_up: float, tau_dn: float, fps: int) -> np.ndarray:
    """Critically damped spring with separate rise and fall time constants."""
    if len(target) == 0:
        return np.zeros(0, np.float32)
    x = float(target[0])
    v = 0.0
    out = np.zeros(len(target), np.float32)
    dt = 1.0 / fps
    for i, tg in enumerate(target):
        w = 1.0 / (tau_up if tg > x else tau_dn)
        for _ in range(4):
            h = dt / 4.0
            a = -2.0 * w * v - w * w * (x - float(tg))
            v += a * h
            x += v * h
        out[i] = x
    return np.clip(out, 0.0, 1.6)


def blink_curve(
    t: float,
    blinks: list[float],
    close_s: float = 0.055,
    hold_s: float = 0.0,
    open_s: float = 0.085,
) -> float:
    """Fast close, optional full-closed hold, slightly slower open."""
    amt = 0.0
    for b in blinks:
        d = t - float(b)
        if -close_s <= d < 0.0:
            u = (d + close_s) / max(close_s, 1e-4)
            amt = max(amt, float(smoothstep(u)))
        elif 0.0 <= d < hold_s:
            amt = 1.0
        elif hold_s <= d <= hold_s + open_s:
            u = (d - hold_s) / max(open_s, 1e-4)
            amt = max(amt, float(1.0 - smoothstep(u)))
    return amt


# ------------------------------------------------------------------ flow morph
def dis_pair(a: np.ndarray, b: np.ndarray, flow_sigma: float) -> tuple[np.ndarray, np.ndarray]:
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    ga = cv2.cvtColor(np.clip(a, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(np.clip(b, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
    f01 = dis.calc(ga, gb, None)
    f10 = dis.calc(gb, ga, None)
    f01 = cv2.GaussianBlur(f01, (0, 0), flow_sigma)
    f10 = cv2.GaussianBlur(f10, (0, 0), flow_sigma)
    return f01, f10


class Morph:
    def __init__(self, I0: np.ndarray, I1: np.ndarray, flow_sigma: float, pin: np.ndarray | None = None):
        self.I0 = I0
        self.I1 = I1
        self.f01, self.f10 = dis_pair(I0, I1, flow_sigma)
        self.pin = pin
        if pin is not None:
            self.f01 = self.f01 * pin[..., None]
            self.f10 = self.f10 * pin[..., None]
        H, W = I0.shape[:2]
        self.yy, self.xx = np.mgrid[0:H, 0:W].astype(np.float32)

    def __call__(self, t: float) -> np.ndarray:
        t = float(np.clip(t, 0.0, 1.0))
        if t <= 0.001:
            return self.I0
        if t >= 0.999:
            return self.I1
        xx, yy = self.xx, self.yy
        a = cv2.remap(
            self.I0,
            xx - t * self.f01[..., 0],
            yy - t * self.f01[..., 1],
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REFLECT,
        )
        b = cv2.remap(
            self.I1,
            xx - (1.0 - t) * self.f10[..., 0],
            yy - (1.0 - t) * self.f10[..., 1],
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REFLECT,
        )
        out = (1.0 - t) * a.astype(np.float32) + t * b.astype(np.float32)
        if self.pin is not None:
            hard = (self.pin <= 0.0)[..., None]
            out = np.where(hard, self.I0, out)
        return out


# ------------------------------------------------------------------- jaw morph
def smooth1(a: np.ndarray, sig: float) -> np.ndarray:
    return cv2.GaussianBlur(np.asarray(a, np.float32).reshape(1, -1), (0, 0), sig).ravel()


def track_min(img: np.ndarray, guess: np.ndarray, rad: int, x0: int, x1: int) -> np.ndarray:
    gray = cv2.cvtColor(np.clip(img, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = cv2.GaussianBlur(gray, (1, 5), 0)
    H, W = img.shape[:2]
    x0 = max(0, min(W - 1, int(x0)))
    x1 = max(x0 + 1, min(W, int(x1)))
    out = np.full(W, np.nan)
    for x in range(x0, x1):
        yg = int(guess[x])
        lo = max(0, yg - rad)
        hi = min(H, yg + rad)
        if hi <= lo:
            out[x] = float(np.clip(yg, 0, H - 1))
        else:
            out[x] = lo + int(np.argmin(g[lo:hi, x]))
    xs = np.arange(W)
    ok = ~np.isnan(out)
    return smooth1(np.interp(xs, xs[ok], out[ok]), 5.0)


def track_ridge(img: np.ndarray, y_start: np.ndarray, y_end: int, x0: int, x1: int, band: float | None = None) -> np.ndarray:
    gray = cv2.cvtColor(np.clip(img, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)
    g = cv2.GaussianBlur(gray, (1, 7), 0)
    H, W = img.shape[:2]
    x0 = max(0, min(W - 1, int(x0)))
    x1 = max(x0 + 1, min(W, int(x1)))
    out = np.full(W, np.nan)
    for x in range(x0, x1):
        a = max(0, min(H - 2, int(y_start[x])))
        b = max(a + 1, min(H, int(y_end)))
        if band is not None:
            # Keep the search inside a band that follows y_start, so a sloped lip cannot
            # lose argmax to brighter chin scales or collar highlights further down.
            b = max(a + 1, min(b, a + int(band)))
        out[x] = a + int(np.argmax(g[a:b, x]))
    xs = np.arange(W)
    ok = ~np.isnan(out)
    return smooth1(np.interp(xs, xs[ok], out[ok]), 6.0)


class Jaw:
    """Closed base -> open painted cel, driven by lower-lip ridge motion."""

    def __init__(self, base: np.ndarray, opened: np.ndarray, mcfg: dict[str, Any]):
        self.B = base
        self.O = opened
        H, W = base.shape[:2]
        self.H, self.W = H, W
        self.yy, self.xx = np.mgrid[0:H, 0:W].astype(np.float32)
        xs = np.arange(W, dtype=np.float32)
        guess = np.interp(xs, mcfg["seam_guess_x"], mcfg["seam_guess_y"])
        self.S = track_min(
            base,
            guess,
            int(mcfg.get("seam_track_rad", 12)),
            int(mcfg.get("seam_track_x0", int(W * 0.29))),
            int(mcfg.get("seam_track_x1", int(W * 0.69))),
        )
        rx0 = int(mcfg.get("ridge_track_x0", int(W * 0.30)))
        rx1 = int(mcfg.get("ridge_track_x1", int(W * 0.68)))
        self.Lb = track_ridge(base, self.S + float(mcfg.get("base_ridge_offset", 4.0)), int(mcfg["base_ridge_y_end"]), rx0, rx1, mcfg.get("base_ridge_band"))
        self.Lo = track_ridge(opened, self.S + float(mcfg.get("open_ridge_offset", 30.0)), int(mcfg["open_ridge_y_end"]), rx0, rx1, mcfg.get("open_ridge_band"))
        self.XL = float(mcfg["corner_left_x"])
        self.XR = float(mcfg["corner_right_x"])
        u = np.clip((self.xx - self.XL) / max(self.XR - self.XL, 1e-3), 0.0, 1.0)
        self.hx = np.clip(np.sin(np.pi * u), 0.0, 1.0) ** 0.8
        self.hx[(self.xx <= self.XL) | (self.xx >= self.XR)] = 0.0
        vy = 1.0 - smoothstep((self.yy - float(mcfg["jaw_vy_y0"])) / float(mcfg["jaw_vy_span"]))
        if bool(mcfg.get("lock_upper_lip", False)):
            # Hard upper-lip lock: 0 at and above seam S, 2 px feather below S
            self.pin = smoothstep((self.yy - self.S[None, :]) / 2.0)
            self.pin[self.yy <= self.S[None, :]] = 0.0
            hx_cav = smoothstep(u / 0.10) * smoothstep((1.0 - u) / 0.10)
            hx_cav[(self.xx <= self.XL) | (self.xx >= self.XR)] = 0.0
            self.fall = self.hx * vy * self.pin
            self.xw = hx_cav * smoothstep((self.yy - self.S[None, :]) / 1.5)
        else:
            # Skull pin: 0 at and above seam-2, 1 at seam+1 (3 px feather on upper-lip rim)
            self.pin = smoothstep((self.yy - (self.S[None, :] - 2.0)) / 3.0)
            self.pin[self.yy <= self.S[None, :] - 2.0] = 0.0
            self.fall = self.hx * vy * self.pin
            self.xw = self.hx * smoothstep((self.yy - self.S[None, :]) / 1.5)
        self.last: tuple[np.ndarray, np.ndarray, np.ndarray] = (
            self.S[None, :] * np.ones_like(self.yy),
            self.Lb[None, :] * np.ones_like(self.yy),
            np.zeros_like(self.yy),
        )

    def __call__(self, o: float, src_open: np.ndarray | None = None, Lo: np.ndarray | None = None) -> np.ndarray:
        o = float(np.clip(o, 0.0, 1.25))
        if o <= 0.001:
            self.last = (
                self.S[None, :] * np.ones_like(self.yy),
                self.Lb[None, :] * np.ones_like(self.yy),
                np.zeros_like(self.yy),
            )
            return self.B.copy()
        O = self.O if src_open is None else src_open
        Lo_use = self.Lo if Lo is None else Lo
        drop = o * (Lo_use[None, :] - self.Lb[None, :]) * self.fall
        bnd = self.Lb[None, :] + drop
        top = self.S[None, :]
        base_w = cv2.remap(
            self.B,
            self.xx,
            (self.yy - drop).astype(np.float32),
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REFLECT,
        )
        v = (self.yy - top) / np.maximum(bnd - top, 1e-3)
        src_y = self.S[None, :] + np.clip(v, 0.0, 1.0) * (Lo_use[None, :] - self.S[None, :])
        inner = cv2.remap(
            O,
            self.xx,
            src_y.astype(np.float32),
            cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REFLECT,
        )
        alpha = smoothstep((self.yy - top) / 2.0) * smoothstep((bnd - self.yy) / 2.5) * (bnd - top > 1.5)
        alpha = alpha * self.xw
        out = base_w * (1.0 - alpha[..., None]) + inner * alpha[..., None]
        hard = (self.pin <= 0.0)[..., None]
        self.last = (
            np.broadcast_to(top, out.shape[:2]).copy(),
            np.broadcast_to(bnd, out.shape[:2]).copy(),
            alpha.copy(),
        )
        return np.where(hard, self.B, out)




class DISMorph:
    """DIS optical-flow bidirectional morph with optional motion-envelope and skull pin."""
    def __init__(
        self,
        I0: np.ndarray,
        I1: np.ndarray,
        sigma: float = 7.0,
        pin: np.ndarray | None = None,
        mask: np.ndarray | None = None,
    ):
        self.I0 = I0.astype(np.float32)
        self.I1 = I1.astype(np.float32)
        self.pin = pin
        g0 = cv2.cvtColor(np.clip(self.I0, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
        g1 = cv2.cvtColor(np.clip(self.I1, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY)
        dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        dis.setFinestScale(1)
        f01 = dis.calc(g0, g1, None)
        f10 = dis.calc(g1, g0, None)
        if mask is not None:
            f01 *= mask[..., None]
            f10 *= mask[..., None]
        if sigma > 0:
            for c in range(2):
                f01[..., c] = cv2.GaussianBlur(f01[..., c], (0, 0), sigma)
                f10[..., c] = cv2.GaussianBlur(f10[..., c], (0, 0), sigma)
        if pin is not None:
            f01 *= pin[..., None]
            f10 *= pin[..., None]
        self.f01 = f01
        self.f10 = f10
        H, W = self.I0.shape[:2]
        self.yy, self.xx = np.mgrid[0:H, 0:W].astype(np.float32)

    def __call__(self, t: float) -> np.ndarray:
        t = float(np.clip(t, 0.0, 1.0))
        if t <= 0.001:
            return self.I0.copy()
        if t >= 0.999:
            out = self.I1.copy()
        else:
            a = cv2.remap(
                self.I0,
                (self.xx - t * self.f01[..., 0]).astype(np.float32),
                (self.yy - t * self.f01[..., 1]).astype(np.float32),
                cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REFLECT,
            )
            b = cv2.remap(
                self.I1,
                (self.xx - (1.0 - t) * self.f10[..., 0]).astype(np.float32),
                (self.yy - (1.0 - t) * self.f10[..., 1]).astype(np.float32),
                cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REFLECT,
            )
            out = (1.0 - t) * a.astype(np.float32) + t * b.astype(np.float32)
        if self.pin is not None:
            out = np.where((self.pin <= 0.0)[..., None], self.I0, out)
        return out


class HybridJaw34:
    """3/4-profile hybrid jaw: DIS optical-flow exterior (full 3D chin + far-side silhouette,
    zero teabag bunching, stationary background/accessories untouched) + parametric inner cavity
    reveal (zero double-lip ghost) + strict upper-lip lock at seam S."""
    def __init__(
        self,
        A: np.ndarray,
        C: np.ndarray,
        D: np.ndarray,
        jaw: Jaw,
        Ld: np.ndarray,
        pin: np.ndarray,
        env_m: np.ndarray,
        mcfg: dict[str, Any],
    ):
        self.A = A.astype(np.float32)
        self.C = C.astype(np.float32)
        self.D = D.astype(np.float32)
        self.S = jaw.S
        self.Lb = jaw.Lb
        self.Lc = jaw.Lo
        self.Ld = Ld
        self.pin = pin
        H, W = A.shape[:2]
        self.yy, self.xx = np.mgrid[0:H, 0:W].astype(np.float32)
        XL = float(mcfg["corner_left_x"])
        XR = float(mcfg["corner_right_x"])
        u_cav = np.clip((self.xx - XL) / max(XR - XL, 1e-3), 0.0, 1.0)
        hx_cav = smoothstep(u_cav / 0.08) * smoothstep((1.0 - u_cav) / 0.08)
        hx_cav[(self.xx <= XL) | (self.xx >= XR)] = 0.0
        self.xw = hx_cav * smoothstep((self.yy - self.S[None, :]) / 1.5)
        sigma = float(mcfg.get("dis_flow_sigma", 7.0))
        self.m_AC = DISMorph(self.A, self.C, sigma, self.pin, env_m)
        self.m_CD = DISMorph(self.C, self.D, sigma, self.pin, env_m)
        self.last: tuple[np.ndarray, np.ndarray, np.ndarray] = (
            self.S[None, :] * np.ones_like(self.yy),
            self.Lb[None, :] * np.ones_like(self.yy),
            np.zeros_like(self.yy),
        )

    def _pair(self, morph: DISMorph, I1: np.ndarray, L0: np.ndarray, L1: np.ndarray, t: float) -> np.ndarray:
        t = float(np.clip(t, 0.0, 1.0))
        top = self.S[None, :]
        bnd = L0[None, :] * (1.0 - t) + L1[None, :] * t
        if t <= 0.001:
            out = morph.I0.copy()
            alpha = np.zeros_like(self.yy)
        elif t >= 0.999:
            out = morph.I1.copy()
            alpha = smoothstep((self.yy - top) / 2.0) * smoothstep((bnd - self.yy) / 3.0) * self.xw
        else:
            a = cv2.remap(
                morph.I0,
                (self.xx - t * morph.f01[..., 0]).astype(np.float32),
                (self.yy - t * morph.f01[..., 1]).astype(np.float32),
                cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REFLECT,
            ).astype(np.float32)
            b = cv2.remap(
                morph.I1,
                (self.xx - (1.0 - t) * morph.f10[..., 0]).astype(np.float32),
                (self.yy - (1.0 - t) * morph.f10[..., 1]).astype(np.float32),
                cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_REFLECT,
            ).astype(np.float32)
            # Flow-aligned zero-split blend: inside mouth opening (S..bnd+8), smoothly shift
            # weight toward b=warp(I1) so closed-lip skin never ghosts and painted tongue stays crisp.
            cav = (
                smoothstep((self.yy - top) / 2.0)
                * smoothstep((bnd + 8.0 - self.yy) / 10.0)
                * self.xw
                * smoothstep(t / 0.25)
            )
            wb = np.clip(t + (1.0 - t) * cav, 0.0, 1.0)[..., None]
            out = (1.0 - wb) * a + wb * b
            alpha = cav
        hard = (self.pin <= 0.0)[..., None]
        self.last = (
            np.broadcast_to(top, out.shape[:2]).copy(),
            np.broadcast_to(bnd, out.shape[:2]).copy(),
            alpha.copy(),
        )
        return np.where(hard, self.A, out)

    def __call__(self, o: float) -> np.ndarray:
        o = float(np.clip(o, 0.0, 1.0))
        if o <= 0.001:
            self.last = (
                self.S[None, :] * np.ones_like(self.yy),
                self.Lb[None, :] * np.ones_like(self.yy),
                np.zeros_like(self.yy),
            )
            return self.A.copy()
        if o <= 0.65:
            return self._pair(self.m_AC, self.C, self.Lb, self.Lc, o / 0.65)
        return self._pair(self.m_CD, self.D, self.Lc, self.Ld, (o - 0.65) / 0.35)




class CleanCelJaw:
    """Pixel-locked 3/4 cel interpolation pinned at nose_lock_y (above cel_D's arched
    upper lip, never slicing seam S), zero cutout masks, zero F/open crossfade ghosts,
    and smooth S-curve transitions toward crisp painted cels (A, C, D, F)."""
    def __init__(
        self,
        A: np.ndarray,
        C: np.ndarray,
        D: np.ndarray,
        F: np.ndarray,
        nose_lock_y: float,
        sigma: float = 5.0,
        env_dilate: int = 39,
        collar_mask: np.ndarray | None = None,
    ):
        self.A = A.astype(np.float32)
        self.C = C.astype(np.float32)
        self.D = D.astype(np.float32)
        self.F = F.astype(np.float32)
        H, W = A.shape[:2]
        yy = np.mgrid[0:H, 0:W][0].astype(np.float32)
        self.pin = smoothstep((yy - nose_lock_y) / 14.0)
        self.pin[yy <= nose_lock_y] = 0.0
        diff = np.maximum(
            np.maximum(np.abs(self.D - self.A).max(axis=2), np.abs(self.C - self.A).max(axis=2)),
            np.abs(self.F - self.A).max(axis=2),
        )
        k = max(5, int(env_dilate) | 1)
        env = cv2.dilate((diff > 8.0).astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        self.env = np.clip(cv2.GaussianBlur(env, (0, 0), max(6.0, k * 0.30)) * 1.5, 0.0, 1.0) * self.pin
        if collar_mask is not None:
            self.env *= collar_mask
        self.m_AC = DISMorph(self.A, self.C, sigma, self.pin, self.env)
        self.m_CD = DISMorph(self.C, self.D, sigma, self.pin, self.env)
        self.m_AF = DISMorph(self.A, self.F, sigma, self.pin, self.env)
        z = np.zeros((H, W), np.float32)
        self.last: tuple[np.ndarray, np.ndarray, np.ndarray] = (z, z, z)

    def __call__(self, o: float, p: float = 0.0) -> np.ndarray:
        o_eff = float(np.clip(o * (1.0 - float(np.clip(p, 0.0, 1.0))) ** 2.5, 0.0, 1.0))
        p_eff = float(np.clip(p * (1.0 - float(np.clip(o_eff / 0.25, 0.0, 1.0))), 0.0, 1.0))
        if p_eff > 0.05 and o_eff < 0.14:
            return self.m_AF(float(smoothstep(p_eff)))
        if o_eff <= 0.02:
            return self.A.copy()
        if o_eff <= 0.60:
            return self.m_AC(float(smoothstep(o_eff / 0.60)))
        return self.m_CD(float(smoothstep((o_eff - 0.60) / 0.40)))




class DiscreteCelJaw:
    """Pixel-locked 3/4 discrete cel-pose jaw (zero optical-flow warping, zero crossfade
    splitting). Selects one crisp painted cel (A, F, C, E, D) per frame from the Rhubarb
    viseme cue and audio envelope, composited cleanly inside the mouth/jaw diff envelope
    pinned below nose_lock_y."""
    OPEN_MAP = {"A": 0.0, "F": 0.22, "C": 0.65, "E": 0.65, "D": 1.0}

    def __init__(
        self,
        A: np.ndarray,
        C: np.ndarray,
        D: np.ndarray,
        F: np.ndarray,
        nose_lock_y: float,
        E: np.ndarray | None = None,
        env_dilate: int = 25,
        collar_mask: np.ndarray | None = None,
    ):
        self.cels: dict[str, np.ndarray] = {
            "A": A.astype(np.float32),
            "C": C.astype(np.float32),
            "D": D.astype(np.float32),
            "F": F.astype(np.float32),
        }
        if E is not None:
            self.cels["E"] = E.astype(np.float32)
        H, W = A.shape[:2]
        yy = np.mgrid[0:H, 0:W][0].astype(np.float32)
        self.pin = smoothstep((yy - nose_lock_y) / 14.0)
        self.pin[yy <= nose_lock_y] = 0.0
        diff = np.zeros((H, W), np.float32)
        for k, im in self.cels.items():
            if k == "A":
                continue
            diff = np.maximum(diff, np.abs(im - self.cels["A"]).max(axis=2))
        k = max(5, int(env_dilate) | 1)
        env = cv2.dilate((diff > 8.0).astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
        self.env = np.clip(cv2.GaussianBlur(env, (0, 0), max(5.0, k * 0.28)) * 1.5, 0.0, 1.0) * self.pin
        if collar_mask is not None:
            self.env *= collar_mask
        z = np.zeros((H, W), np.float32)
        self.last: tuple[np.ndarray, np.ndarray, np.ndarray] = (z, z, z)

    def choose_key(self, cue: str, env_val: float, open_scale: float = 1.0) -> str:
        if cue in ("X", "A") or env_val < 0.02:
            return "A"
        if cue in ("B", "G"):
            return "A" if env_val < 0.03 else "F"
        if cue == "D":
            return "D"
        if cue in ("C", "H"):
            if env_val > 0.85 and open_scale >= 1.2:
                return "D"
            return "C"
        if cue in ("E", "F"):
            if "E" in self.cels and (cue == "E" or env_val >= 0.08):
                return "E"
            return "F"
        return "A"

    def build_sequence(self, vals: list[str], env: np.ndarray, open_scale: float = 1.0, hold_on_n: int = 2) -> list[str]:
        seq = [self.choose_key(vals[i], float(env[i]), open_scale) for i in range(len(vals))]
        h = max(1, int(hold_on_n))
        if h > 1:
            held: list[str] = []
            for i in range(len(seq)):
                # Never hold an open mouth onto an X silence frame
                if vals[i] == "X":
                    held.append("A")
                else:
                    src_i = (i // h) * h
                    held.append(seq[src_i] if vals[src_i] != "X" else seq[i])
            seq = held
        return seq

    def render_key(self, key: str) -> np.ndarray:
        return self.cels.get(key, self.cels["A"]).copy()


def eye_interior_mask(shape: tuple[int, int], eyes_cfg: dict[str, Any]) -> np.ndarray:
    m = np.zeros(shape, np.float32)
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float32)
    for ex, ey, ew, eh, tilt in eyes_cfg["interiors"]:
        un = (xx - ex) / (ew + 4.0)
        yc = ey + tilt * un
        rr = np.sqrt(np.clip(1.0 - un ** 2, 0.0, 1.0))
        top = yc - (eh + 3.0) * rr
        bot = yc + (eh + 3.0) * rr
        inside = (np.abs(un) < 1.0) & (yy > top) & (yy < bot)
        a = smoothstep(np.minimum(yy - top, bot - yy) / 3.0) * smoothstep((1.0 - np.abs(un)) * ew / 4.0) * inside
        m = np.maximum(m, a)
    return m


def eye_zone_mask(shape: tuple[int, int], eyes_cfg: dict[str, Any]) -> np.ndarray:
    H, W = shape
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    e = np.zeros(shape, np.float32)
    rx = float(eyes_cfg.get("zone_rx", 120.0))
    ry = float(eyes_cfg.get("zone_ry", 100.0))
    for ex, ey in eyes_cfg["zones"]:
        d = np.sqrt(((xx - ex) / rx) ** 2 + ((yy - ey) / ry) ** 2)
        e = np.maximum(e, smoothstep((1.0 - d) * ry / 28.0))
    e *= smoothstep((float(eyes_cfg["zone_bottom_y"]) - yy) / 18.0)
    e *= smoothstep((yy - float(eyes_cfg["zone_top_y"])) / 20.0)
    return e


def seam_pin(shape: tuple[int, int], S: np.ndarray, strict: bool = False) -> np.ndarray:
    H, W = shape
    yy = np.mgrid[0:H, 0:W][0].astype(np.float32)
    if strict:
        pin = smoothstep((yy - S[None, :]) / 2.0)
        pin[yy <= S[None, :]] = 0.0
        return pin
    pin = smoothstep((yy - (S[None, :] - 2.0)) / 3.0)
    pin[yy <= S[None, :] - 2.0] = 0.0
    return pin


def mouth_zone_mask(shape: tuple[int, int], mcfg: dict[str, Any]) -> np.ndarray:
    """Feathered mouth/jaw/chin zone, kept off the collar trim."""
    H, W = shape
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - float(mcfg["zone_cx"])) / float(mcfg["zone_rx"])) ** 2 +
                ((yy - float(mcfg["zone_cy"])) / float(mcfg["zone_ry"])) ** 2)
    m = smoothstep((1.0 - d) * 180.0 / 48.0)
    m *= smoothstep((yy - float(mcfg["zone_top_y"])) / 20.0)
    right_edge = np.interp(yy, mcfg["collar_guard_y"], mcfg["collar_guard_x"])
    m *= smoothstep((right_edge - 10.0 - xx) / 22.0)
    m *= smoothstep((xx - float(mcfg["zone_left_x"])) / 30.0)
    return m


def gauss(xx: np.ndarray, yy: np.ndarray, cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
    return np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)).astype(np.float32)


def build_life_channels(
    vals: list[str],
    env: np.ndarray,
    cues: list[dict[str, Any]],
    nframes: int,
    fps: int,
    flare_accents: list[list[float]],
) -> dict[str, Any]:
    n = nframes
    tarr = (np.arange(n, dtype=np.float32) + 0.5) / fps
    tip_t = np.array([{"H": 1.0, "G": 0.8, "B": 0.35}.get(v, 0.0) for v in vals], np.float32)
    tip = spring(tip_t, 0.045, 0.060, fps)
    wide_t = np.array([{"D": 1.0, "C": 0.6, "E": 0.5}.get(v, 0.0) for v in vals], np.float32)
    wide = spring(wide_t, 0.060, 0.080, fps)
    roll_t = wide * np.sin(2.0 * np.pi * tarr / 0.55)
    roll = spring(roll_t * 0.5 + 0.5, 0.07, 0.07, fps) * 2.0 - 1.0
    lift_t = np.clip(
        np.array([{"D": 1.0, "C": 0.7, "E": 0.75}.get(v, 0.0) for v in vals], np.float32) * (0.6 + 0.4 * env),
        0.0,
        1.0,
    )
    lift = spring(lift_t, 0.055, 0.075, fps)
    flare_t = np.zeros(n, np.float32)
    onsets = [0.0]
    for k in range(1, len(cues)):
        if cues[k - 1]["value"] == "X" and cues[k]["value"] != "X" and float(cues[k]["start"]) > 0.3:
            onsets.append(float(cues[k]["start"]))
    for t_on in onsets:
        c = max(t_on - 0.06, 0.04)
        flare_t = np.maximum(flare_t, np.exp(-0.5 * ((tarr - c) / 0.075) ** 2).astype(np.float32))
    for a0, a1 in flare_accents:
        mid = 0.5 * (float(a0) + float(a1))
        flare_t = np.maximum(flare_t, 0.55 * np.exp(-0.5 * ((tarr - mid) / 0.11) ** 2).astype(np.float32))
    flare = spring(flare_t, 0.040, 0.070, fps)
    return dict(tip=tip, wide=wide, roll=roll, lift=lift, flare=flare, onsets=onsets)


def eval_beats(t: float, beats: list[dict[str, Any]]) -> float:
    best = 0.0
    for b in beats:
        w = float(b.get("weight", 1.0))
        val = w * bump(t, float(b["start"]), float(b["end"]), float(b.get("attack", 0.18)), float(b.get("release", 0.22)))
        if val > best:
            best = val
    return best


def generate_cues_with_rhubarb(
    rhubarb_bin: str,
    audio_path: str,
    recognizer: str = "phonetic",
    dialog_file: str | None = None,
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="rhubarb-cues-") as td:
        wav16 = os.path.join(td, "in-16k.wav")
        out_json = os.path.join(td, "cues.json")
        r_ff = run_cmd([
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-i", audio_path, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav16,
        ])
        if r_ff.returncode != 0:
            raise RuntimeError(f"ffmpeg 16k conversion failed: {r_ff.stderr.strip()}")
        cmd = [rhubarb_bin, "-f", "json", "-r", recognizer, "-o", out_json]
        if dialog_file:
            cmd.extend(["-d", dialog_file])
        cmd.append(wav16)
        r_rh = run_cmd(cmd)
        if r_rh.returncode != 0:
            raise RuntimeError(f"rhubarb failed ({r_rh.returncode}): {r_rh.stderr.strip()}")
        with open(out_json, "r", encoding="utf-8") as fh:
            return json.load(fh)


class InputError(ValueError):
    """Bad CLI input; reported as 'ERROR: ...' with exit code 2 and no traceback."""


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


_MISSING = object()


def _get(cfg: dict[str, Any], path: str) -> Any:
    cur: Any = cfg
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return _MISSING
        cur = cur[part]
    return cur


def _check_num(cfg, path, errors, positive=False):
    v = _get(cfg, path)
    if v is _MISSING:
        errors.append(f"missing required config key '{path}'")
    elif not _is_num(v):
        errors.append(f"config key '{path}' must be a finite number, got {v!r}")
    elif positive and float(v) <= 0:
        errors.append(f"config key '{path}' must be > 0, got {v!r}")


def _check_num_list(cfg, path, errors, length=None, increasing=False, allow_empty=False):
    v = _get(cfg, path)
    if v is _MISSING:
        errors.append(f"missing required config key '{path}'")
        return
    if not isinstance(v, list) or (not v and not allow_empty) or not all(_is_num(x) for x in v):
        errors.append(f"config key '{path}' must be a list of finite numbers")
        return
    if length is not None and len(v) != length:
        errors.append(f"config key '{path}' must have {length} numbers, got {len(v)}")
    if increasing and any(float(v[i]) >= float(v[i + 1]) for i in range(len(v) - 1)):
        errors.append(f"config key '{path}' must be strictly increasing")


def _check_points(cfg, path, errors, width):
    v = _get(cfg, path)
    if v is _MISSING:
        errors.append(f"missing required config key '{path}'")
        return
    if not isinstance(v, list) or not v:
        errors.append(f"config key '{path}' must be a non-empty list")
        return
    for i, item in enumerate(v):
        if not isinstance(item, list) or len(item) != width or not all(_is_num(x) for x in item):
            errors.append(f"config key '{path}[{i}]' must be a list of {width} finite numbers")


# Required nested config keys (every field the renderer reads without a default).
_CFG_NUMS = [
    "mouth.base_ridge_y_end", "mouth.open_ridge_y_end", "mouth.wide_ridge_y_end",
    "mouth.corner_left_x", "mouth.corner_right_x", "mouth.center_x",
    "mouth.jaw_vy_y0", "mouth.jaw_vy_span",
    "mouth.zone_cx", "mouth.zone_cy", "mouth.zone_top_y", "mouth.zone_left_x",
    "mouth.skin_left_x", "mouth.skin_bottom_y",
    "nose.lock_y", "nose.bridge_cx", "nose.bridge_cy",
    "nose.bridge_hard_half_w", "nose.bridge_hard_y0", "nose.bridge_hard_y1",
    "eyes.zone_top_y", "eyes.zone_bottom_y", "eyes.under_eye_top_y", "eyes.under_eye_bottom_y",
    "head.pivot_x", "head.pivot_y",
]
_CFG_POS_NUMS = [
    "mouth.zone_rx", "mouth.zone_ry",
    "nose.bridge_rx", "nose.bridge_ry",
]
_CFG_OPTIONAL_NUMS = [
    "mouth.seam_track_rad", "mouth.seam_track_x0", "mouth.seam_track_x1",
    "mouth.ridge_track_x0", "mouth.ridge_track_x1", "mouth.base_ridge_offset", "mouth.open_ridge_offset",
    "mouth.base_ridge_band", "mouth.open_ridge_band",
    "mouth.tongue_half_w", "mouth.tongue_sheen_w", "mouth.lip_inward_span",
    "eyes.zone_rx", "eyes.zone_ry", "head.scale", "flow_sigma",
    "video.out_width", "video.out_height", "video.crop_x0", "video.crop_y0",
    "video.crop_width", "video.crop_height", "video.crf", "video.audio_rate",
]


def validate_config(cfg: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for sec in ("mouth", "nose", "eyes", "cheeks", "head"):
        if sec in cfg and not isinstance(cfg[sec], dict):
            errors.append(f"config section '{sec}' must be an object")
    if errors:
        return errors
    for p in _CFG_NUMS:
        _check_num(cfg, p, errors)
    for p in _CFG_POS_NUMS:
        _check_num(cfg, p, errors, positive=True)
    for p in _CFG_OPTIONAL_NUMS:
        if _get(cfg, p) is not _MISSING:
            _check_num(cfg, p, errors)
    for sec in ("video", "performance", "cel_files"):
        if sec in cfg and not isinstance(cfg[sec], dict):
            errors.append(f"config section '{sec}' must be an object")
    if "cel_files" in cfg and isinstance(cfg["cel_files"], dict):
        for k, v in cfg["cel_files"].items():
            if not isinstance(v, str):
                errors.append(f"config key 'cel_files.{k}' must be a file name string")
    _check_num_list(cfg, "mouth.seam_guess_x", errors, increasing=True)
    _check_num_list(cfg, "mouth.seam_guess_y", errors)
    gx, gy = _get(cfg, "mouth.seam_guess_x"), _get(cfg, "mouth.seam_guess_y")
    if isinstance(gx, list) and isinstance(gy, list) and len(gx) != len(gy):
        errors.append("config keys 'mouth.seam_guess_x' and 'mouth.seam_guess_y' must have the same length")
    _check_num_list(cfg, "mouth.collar_guard_y", errors, increasing=True)
    _check_num_list(cfg, "mouth.collar_guard_x", errors)
    cy, cx = _get(cfg, "mouth.collar_guard_y"), _get(cfg, "mouth.collar_guard_x")
    if isinstance(cy, list) and isinstance(cx, list) and len(cy) != len(cx):
        errors.append("config keys 'mouth.collar_guard_y' and 'mouth.collar_guard_x' must have the same length")
    xl, xr = _get(cfg, "mouth.corner_left_x"), _get(cfg, "mouth.corner_right_x")
    if _is_num(xl) and _is_num(xr) and float(xl) >= float(xr):
        errors.append("config key 'mouth.corner_left_x' must be less than 'mouth.corner_right_x'")
    _check_points(cfg, "nose.nostrils", errors, 4)
    _check_num_list(cfg, "nose.bridge_verify_box", errors, length=4)
    _check_points(cfg, "eyes.interiors", errors, 5)
    _check_points(cfg, "eyes.zones", errors, 2)
    _check_points(cfg, "eyes.brows", errors, 4)
    _check_points(cfg, "eyes.under_eye", errors, 4)
    for p in ("cheeks.pads", "cheeks.walls", "cheeks.corner_down"):
        _check_points(cfg, p, errors, 4)
    if "sheet_crop" in cfg:
        _check_num_list(cfg, "sheet_crop", errors, length=4)
    pcfg = cfg.get("performance", {})
    if isinstance(pcfg, dict):
        if "blinks" in pcfg:
            _check_num_list(cfg, "performance.blinks", errors, allow_empty=True)
        for key in ("quirk_beats", "stern_beats", "head_nod_beats", "head_tilt_beats", "head_settle_beats"):
            if key not in pcfg:
                continue
            beats = pcfg[key]
            if not isinstance(beats, list):
                errors.append(f"config key 'performance.{key}' must be a list")
                continue
            for i, b in enumerate(beats):
                if not isinstance(b, dict) or not _is_num(b.get("start")) or not _is_num(b.get("end")):
                    errors.append(f"config key 'performance.{key}[{i}]' must be an object with numeric 'start' and 'end'")
                    continue
                for opt in ("attack", "release", "weight", "glance_x", "amp", "roll_deg", "shift_x",
                            "nod_amp", "nod_ramp_start", "nod_ramp_dur"):
                    if opt in b and not _is_num(b[opt]):
                        errors.append(f"config key 'performance.{key}[{i}].{opt}' must be a finite number")
        if "flare_accents" in pcfg:
            fa = pcfg["flare_accents"]
            if not isinstance(fa, list):
                errors.append("config key 'performance.flare_accents' must be a list")
            else:
                for i, item in enumerate(fa):
                    if not isinstance(item, list) or len(item) != 2 or not all(_is_num(x) for x in item):
                        errors.append(f"config key 'performance.flare_accents[{i}]' must be [start, end]")
    return errors


def validate_wav(path: str) -> None:
    try:
        channels, sample_rate, frames, sample_bits = read_wav_info(path)
        if channels < 1 or sample_rate < 1 or sample_bits < 1:
            raise InputError(f"--audio is not a valid WAV file: {path}")
        if frames < 1:
            raise InputError(f"--audio WAV file has no audio frames: {path}")
    except WavFormatError as exc:
        raise InputError(f"--audio is not a readable WAV file ({exc}): {path}")
    except OSError as exc:
        raise InputError(f"--audio cannot be read ({exc}): {path}")


def validate_cues(data: Any, source: str) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        raise InputError(f"cues JSON must be an object with a 'mouthCues' list: {source}")
    cues = data.get("mouthCues")
    if not isinstance(cues, list):
        raise InputError(f"cues JSON is missing a 'mouthCues' list: {source}")
    for i, c in enumerate(cues):
        if not isinstance(c, dict):
            raise InputError(f"cues JSON mouthCues[{i}] must be an object: {source}")
        for k in ("start", "end"):
            if not _is_num(c.get(k)):
                raise InputError(f"cues JSON mouthCues[{i}].{k} must be a finite number: {source}")
        if float(c["end"]) < float(c["start"]):
            raise InputError(f"cues JSON mouthCues[{i}] has end before start: {source}")
        if not isinstance(c.get("value"), str) or not c.get("value"):
            raise InputError(f"cues JSON mouthCues[{i}].value must be a non-empty string: {source}")
    return cues


def load_cues_file(path: str) -> list[dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"cues file is not valid JSON ({exc}): {path}")
    return validate_cues(data, path)


def resolve_fps(cli_fps: Any, cfg: dict[str, Any]) -> float:
    if cli_fps is not None:
        raw, label = cli_fps, "--fps"
    else:
        raw, label = cfg.get("video", {}).get("fps", 60) if isinstance(cfg.get("video", {}), dict) else 60, "config video.fps"
    if not _is_num(raw) or float(raw) <= 0:
        raise InputError(f"{label} must be a finite number > 0, got {raw!r}")
    return float(raw)


def probe_duration(audio_path: str) -> float:
    r = run_cmd([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "csv=p=0", audio_path,
    ])
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"ffprobe failed on {audio_path}: {r.stderr.strip()}")
    return float(r.stdout.strip())


def load_config(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict):
        raise ValueError("config JSON must be an object")
    required = ("mouth", "nose", "eyes", "cheeks", "head")
    missing = [k for k in required if k not in cfg]
    if missing:
        raise ValueError(f"Config missing required top-level section(s): {', '.join(missing)}")
    return cfg


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Render 60 fps CPU Rhubarb cel-rig lip-sync video from a 5-plate cel bank and character config JSON."
    )
    ap.add_argument("--image", required=True, help="Path to base closed-mouth character image (PNG/JPG).")
    ap.add_argument("--cels", required=True, help="Directory containing the 5 aligned cel plates (A, C, D, F, blink).")
    ap.add_argument("--audio", required=True, help="Path to dialogue audio WAV file.")
    ap.add_argument("--config", required=True, help="Path to character geometry/landmark config JSON.")
    ap.add_argument("--out", required=True, help="Output MP4 path.")
    ap.add_argument("--cues", default=None, help="Path to Rhubarb cues JSON. If omitted, runs --rhubarb-bin.")
    ap.add_argument("--rhubarb-bin", default="rhubarb", help="Path to Rhubarb CLI binary (used only when --cues is omitted).")
    ap.add_argument("--recognizer", default="phonetic", choices=["phonetic", "pocketSphinx"], help="Rhubarb recognizer when --cues is omitted.")
    ap.add_argument("--dialog", default=None, help="Optional dialog transcript TXT file for Rhubarb when --cues is omitted.")
    ap.add_argument("--sheet", default=None, help="Optional output PNG path for 6-panel verification contact sheet.")
    ap.add_argument("--performance-json", default=None, help="Optional path for per-frame performance log JSON (default: <out>-performance.json).")
    ap.add_argument("--no-performance-json", action="store_true", help="Skip writing the per-frame performance log JSON.")
    ap.add_argument("--raw-performance-out", default=None, help="Optional path to also save the per-frame performance trace as <cut>_raw-performance.json for mixcheck rigsync (same JSON array as the performance log; written even with --no-performance-json).")
    ap.add_argument("--fps", type=float, default=None, help="Override output FPS (default from config video.fps, or 60). Must be > 0.")
    ap.add_argument("--overwrite", "-f", action="store_true", help="Allow replacing an existing --out file (default: refuse with exit 2).")
    ap.add_argument("--plate-frames", type=int, default=None, help="Exact output plate frame count (overrides audio duration; pads silence cleanly with closed mouth).")
    ap.add_argument("--line-offset-frames", type=int, default=0, help="Frame offset inside the plate where the dry dialogue WAV starts (default: 0).")
    ap.add_argument("--no-audio", action="store_true", help="Write video-only conformant plate (-an, -video_track_timescale 60000).")
    ap.add_argument("--dry-run", action="store_true", help="Run every input check (files, WAV, cues JSON, full config, fps, overwrite guard) without writing any files.")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_arg_parser()
    a = ap.parse_args(argv)
    try:
        return _main(a)
    except InputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # never show a raw traceback for bad input or a failed step
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def _main(a: argparse.Namespace) -> int:
    t0 = time.time()

    try:
        cfg = load_config(a.config)
    except Exception as exc:
        print(f"ERROR: failed to load config {a.config}: {exc}", file=sys.stderr)
        return 2

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        print("ERROR: ffmpeg and ffprobe must be on PATH.", file=sys.stderr)
        return 2

    if not os.path.isfile(a.image):
        print(f"ERROR: base image not found: {a.image}", file=sys.stderr)
        return 2
    if not os.path.isfile(a.audio):
        print(f"ERROR: audio file not found: {a.audio}", file=sys.stderr)
        return 2

    cel_files = {**DEFAULT_CEL_FILES, **cfg.get("cel_files", {})}
    cel_paths = {k: os.path.join(a.cels, fname) for k, fname in cel_files.items()}
    for k, p in cel_paths.items():
        if not os.path.isfile(p):
            print(f"ERROR: missing cel plate '{k}': {p}", file=sys.stderr)
            return 2

    if a.cues is not None:
        if not os.path.isfile(a.cues):
            print(f"ERROR: cues file not found: {a.cues}", file=sys.stderr)
            return 2
    else:
        if shutil.which(a.rhubarb_bin) is None and not os.path.isfile(a.rhubarb_bin):
            print(f"ERROR: --cues omitted and rhubarb binary not found: {a.rhubarb_bin}", file=sys.stderr)
            return 2

    base_u8 = cv2.imread(a.image)
    if base_u8 is None:
        print(f"ERROR: could not decode base image: {a.image}", file=sys.stderr)
        return 2
    base = base_u8.astype(np.float32)
    H, W = base.shape[:2]

    cel: dict[str, np.ndarray] = {}
    for k, p in cel_paths.items():
        im = cv2.imread(p)
        if im is None:
            print(f"ERROR: could not decode cel '{k}': {p}", file=sys.stderr)
            return 2
        if im.shape[:2] != (H, W):
            print(f"ERROR: cel '{k}' shape {im.shape[:2]} does not match base image {(H, W)}", file=sys.stderr)
            return 2
        cel[k] = im.astype(np.float32)

    vcfg = cfg.get("video", {})
    fps = 60  # placeholder; validated and set by resolve_fps below
    out_w = int(vcfg.get("out_width", 1280))
    out_h = int(vcfg.get("out_height", 720))
    crop_x0 = int(vcfg.get("crop_x0", 0))
    crop_y0 = int(vcfg.get("crop_y0", 0))
    crop_w = int(vcfg.get("crop_width", W - crop_x0))
    crop_h = int(vcfg.get("crop_height", min(H - crop_y0, int(round(crop_w * out_h / out_w)))))
    crf = str(vcfg.get("crf", 16))
    preset = str(vcfg.get("preset", "medium"))
    audio_bitrate = str(vcfg.get("audio_bitrate", "192k"))
    audio_rate = str(vcfg.get("audio_rate", 48000))
    flow_sigma = float(cfg.get("flow_sigma", 7.0))

    if crop_x0 < 0 or crop_y0 < 0 or crop_x0 + crop_w > W or crop_y0 + crop_h > H:
        print(
            f"ERROR: crop box x=[{crop_x0}:{crop_x0+crop_w}] y=[{crop_y0}:{crop_y0+crop_h}] exceeds image {(W, H)}",
            file=sys.stderr,
        )
        return 2

    cfg_errors = validate_config(cfg)
    if cfg_errors:
        for e in cfg_errors:
            print(f"ERROR: {e} ({a.config})", file=sys.stderr)
        return 2

    fps_f = resolve_fps(a.fps, cfg)
    fps = int(round(fps_f))
    if fps < 1:
        raise InputError(f"fps rounds to {fps}; use a value of at least 0.5")

    validate_wav(a.audio)

    cues: list[dict[str, Any]] | None = None
    if a.cues is not None:
        cues = load_cues_file(a.cues)

    if os.path.exists(a.out) and not a.overwrite:
        raise InputError(f"--out already exists: {a.out} (pass --overwrite / -f to replace it)")
    if os.path.isdir(a.out):
        raise InputError(f"--out is a directory: {a.out}")

    try:
        dur = probe_duration(a.audio)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not math.isfinite(dur) or dur <= 0:
        raise InputError(f"--audio has no usable duration: {a.audio}")
    dry_frames = max(1, int(round(dur * fps)))
    line_offset_frames = max(0, int(getattr(a, "line_offset_frames", 0) or 0))
    nframes = int(a.plate_frames) if getattr(a, "plate_frames", None) is not None else dry_frames

    if a.dry_run:
        cue_note = f"cues={len(cues)} mouth cues" if cues is not None else "cues=generated by rhubarb at render time"
        print(
            f"DRY RUN OK: image={W}x{H}, cels=5 aligned, audio={dur:.3f}s ({nframes} frames @ {fps} fps), "
            f"{cue_note}, config=valid, crop=({crop_x0},{crop_y0},{crop_w}x{crop_h}) -> {out_w}x{out_h}, out={a.out}"
        )
        return 0

    if cues is None:
        try:
            cues_data = generate_cues_with_rhubarb(a.rhubarb_bin, a.audio, a.recognizer, a.dialog)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        cues = validate_cues(cues_data, "rhubarb output")

    mcfg = cfg["mouth"]
    ncfg = cfg["nose"]
    ecfg = cfg["eyes"]
    ccfg = cfg["cheeks"]
    hcfg = cfg["head"]
    pcfg = cfg.get("performance", {})

    blinks = [float(x) for x in pcfg.get("blinks", [])]
    blink_close_s = float(pcfg.get("blink_close_s", 0.055))
    blink_hold_s = float(pcfg.get("blink_hold_s", 0.0))
    blink_open_s = float(pcfg.get("blink_open_s", 0.085))
    quirk_beats = pcfg.get("quirk_beats", [])
    stern_beats = pcfg.get("stern_beats", [])
    flare_accents = pcfg.get("flare_accents", [])
    head_nod_beats = pcfg.get("head_nod_beats", [])
    head_tilt_beats = pcfg.get("head_tilt_beats", [])
    head_settle_beats = pcfg.get("head_settle_beats", [])

    jaw = Jaw(base, cel["C"], mcfg)
    rx0 = int(mcfg.get("ridge_track_x0", int(W * 0.30)))
    rx1 = int(mcfg.get("ridge_track_x1", int(W * 0.68)))
    wide_off = float(mcfg.get("wide_ridge_offset", mcfg.get("open_ridge_offset", 30.0)))
    wide_band = mcfg.get("wide_ridge_band", mcfg.get("open_ridge_band"))
    Ld = track_ridge(cel["D"], jaw.S + wide_off, int(mcfg["wide_ridge_y_end"]), rx0, rx1, wide_band)

    m_blink = Morph(base, cel["blink"], flow_sigma)
    lock_upper = bool(mcfg.get("lock_upper_lip", False))
    pin = seam_pin((H, W), jaw.S, strict=lock_upper)
    m_CD = Morph(cel["C"], cel["D"], flow_sigma, pin)
    m_F = Morph(base, cel["F"], flow_sigma, pin)
    m_A = Morph(base, cel["A"], flow_sigma, pin)

    jaw_mode = str(mcfg.get("jaw_mode", "legacy"))
    hybrid_jaw: HybridJaw34 | None = None
    clean_cel_jaw: CleanCelJaw | None = None
    discrete_cel_jaw: DiscreteCelJaw | None = None
    if jaw_mode == "discrete_cel_34":
        env_dil = int(mcfg.get("env_dilate", 25))
        discrete_cel_jaw = DiscreteCelJaw(
            base, cel["C"], cel["D"], cel["F"],
            float(ncfg["lock_y"]), E=cel.get("E"),
            env_dilate=env_dil,
        )
        mouth_m = discrete_cel_jaw.env.copy()
        mouth_m[discrete_cel_jaw.pin <= 0.0] = 0.0
    elif jaw_mode == "clean_cel_34":
        env_dil = int(mcfg.get("env_dilate", 39))
        clean_cel_jaw = CleanCelJaw(
            base, cel["C"], cel["D"], cel["F"],
            float(ncfg["lock_y"]), float(mcfg.get("dis_flow_sigma", 5.0)),
            env_dilate=env_dil,
        )
        mouth_m = clean_cel_jaw.env.copy()
        mouth_m[clean_cel_jaw.pin <= 0.0] = 0.0
    elif jaw_mode == "hybrid_34":
        diff_env = np.maximum(
            np.maximum(np.abs(cel["D"] - base).max(axis=2), np.abs(cel["C"] - base).max(axis=2)),
            np.abs(cel["F"] - base).max(axis=2),
        )
        env_m = (diff_env > 10.0).astype(np.float32)
        env_m = cv2.dilate(env_m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (33, 33)))
        env_m = cv2.GaussianBlur(env_m, (0, 0), 10.0)
        env_m = np.clip(env_m * 1.4, 0.0, 1.0) * pin
        hybrid_jaw = HybridJaw34(base, cel["C"], cel["D"], jaw, Ld, pin, env_m, mcfg)
        mouth_m = np.maximum(mouth_zone_mask((H, W), mcfg) * pin, env_m)
        mouth_m[pin <= 0.0] = 0.0
    else:
        mouth_m = mouth_zone_mask((H, W), mcfg) * pin
        mouth_m[pin <= 0.0] = 0.0
    eye_m = eye_zone_mask((H, W), ecfg)
    eye_in = eye_interior_mask((H, W), ecfg)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

    if line_offset_frames > 0 or nframes != dry_frames:
        dry_env = envelope(a.audio, dry_frames, fps)
        env = np.zeros(nframes, np.float32)
        copy_n = min(dry_frames, max(0, nframes - line_offset_frames))
        if copy_n > 0:
            env[line_offset_frames:line_offset_frames + copy_n] = dry_env[:copy_n]
        vals = []
        for i in range(nframes):
            ri = i - line_offset_frames
            if ri < 0 or ri >= dry_frames:
                vals.append("X")
            else:
                vals.append(cue_at(cues, (ri + 0.5) / fps))
    else:
        env = envelope(a.audio, nframes, fps)
        vals = [cue_at(cues, (i + 0.5) / fps) for i in range(nframes)]

    open_scale = float(mcfg.get("open_scale", 1.0))
    open_max = float(mcfg.get("open_max", 1.15))
    open_tgt = np.array([OPEN_T.get(v, 0.0) for v in vals], np.float32)
    mod = 0.72 + 0.38 * env
    open_tgt = np.clip(open_tgt * mod * open_scale, 0.0, open_max)
    env_floor = float(mcfg.get("env_floor", 0.0))
    for i, v in enumerate(vals):
        if v == "X":
            open_tgt[i] = 0.0
        elif v == "A":
            open_tgt[i] = 0.0 if env_floor <= 0.0 else max(0.0, float(env[i]) * env_floor * 0.5)
        elif env_floor > 0.0:
            open_tgt[i] = min(open_max, max(float(open_tgt[i]), float(env[i]) * env_floor))
    purse_tgt = np.array([PURSE_T.get(v, 0.0) for v in vals], np.float32)
    press_tgt = np.array([PRESS_T.get(v, 0.0) for v in vals], np.float32)
    tau_up = float(mcfg.get("tau_up", 0.048))
    tau_dn = float(mcfg.get("tau_dn", 0.070))
    opn = spring(open_tgt, tau_up, tau_dn, fps)
    pur = spring(purse_tgt, max(0.060, tau_up), max(0.060, tau_dn), fps)
    prs = spring(press_tgt, 0.040, 0.045, fps)
    max_step = float(mcfg.get("max_step_per_frame", 0.0))
    if max_step > 0.0:
        for arr in (opn, pur):
            for k in range(1, len(arr)):
                d = arr[k] - arr[k - 1]
                if d > max_step:
                    arr[k] = arr[k - 1] + max_step
                elif d < -max_step:
                    arr[k] = arr[k - 1] - max_step
    lead_f = int(mcfg.get("lead_frames", 0))
    if lead_f > 0:
        for arr in (opn, pur, prs):
            if lead_f < len(arr):
                arr[:-lead_f] = arr[lead_f:]
                arr[-lead_f:] = 0.0
    hold_n = int(mcfg.get("hold_on_n", 1))
    if hold_n > 1:
        for arr in (opn, pur, prs):
            for k in range(len(arr)):
                arr[k] = arr[(k // hold_n) * hold_n]
    if line_offset_frames > 0:
        opn[:line_offset_frames] = 0.0
        pur[:line_offset_frames] = 0.0
        prs[:line_offset_frames] = 0.0
    discrete_seq: list[str] | None = None
    if discrete_cel_jaw is not None:
        discrete_seq = discrete_cel_jaw.build_sequence(vals, env, open_scale=open_scale, hold_on_n=hold_n)
        for k in range(nframes):
            opn[k] = DiscreteCelJaw.OPEN_MAP.get(discrete_seq[k], 0.0)
            pur[k] = 1.0 if discrete_seq[k] == "F" else 0.0
            prs[k] = 0.0
    ch6 = build_life_channels(vals, env, cues, nframes, fps, flare_accents)

    nose_lock_y = float(ncfg["lock_y"])
    mouth_cx = float(mcfg["center_x"])
    xl = float(mcfg["corner_left_x"])
    xr = float(mcfg["corner_right_x"])
    Sx = jaw.S[None, :]

    d_up = Sx - yy
    lip_band = smoothstep((18.0 - d_up) / 12.0) * smoothstep((d_up + 3.0) / 3.0)
    lip_band[d_up >= 18.0] = 0.0
    lip_band[yy <= nose_lock_y] = 0.0
    lip_cx = np.clip(np.sin(np.pi * np.clip((xx - xl) / max(xr - xl, 1e-3), 0.0, 1.0)), 0.0, 1.0) ** 0.6
    lip_band = lip_band * (0.35 + 0.65 * lip_cx)

    cheek = np.zeros((H, W), np.float32)
    for cx, cy, rx, ry in ccfg["pads"]:
        cheek = np.maximum(cheek, gauss(xx, yy, cx, cy, rx, ry))
    cheek *= smoothstep((yy - nose_lock_y) / 8.0)

    cheek_wall = np.zeros((H, W), np.float32)
    for cx, cy, rx, ry in ccfg["walls"]:
        cheek_wall = np.maximum(cheek_wall, gauss(xx, yy, cx, cy, rx, ry))
    cheek_wall = np.maximum(cheek_wall, cheek)
    cheek_wall *= smoothstep((yy - nose_lock_y) / 14.0)

    corner_dn = np.zeros((H, W), np.float32)
    for cx, cy, rx, ry in ccfg["corner_down"]:
        corner_dn = np.maximum(corner_dn, gauss(xx, yy, cx, cy, rx, ry))
    corner_dn *= smoothstep((yy - nose_lock_y) / 14.0)

    collar_x = np.interp(yy, mcfg["collar_guard_y"], mcfg["collar_guard_x"])
    skin_lim = (
        smoothstep((collar_x - 14.0 - xx) / 26.0)
        * smoothstep((xx - float(mcfg["skin_left_x"])) / 26.0)
        * (1.0 - smoothstep((yy - float(mcfg["skin_bottom_y"])) / 70.0))
    )
    cheek_wall *= skin_lim
    corner_dn *= skin_lim
    cheek *= skin_lim

    bcx = float(ncfg["bridge_cx"])
    bcy = float(ncfg["bridge_cy"])
    nb = gauss(xx, yy, bcx, bcy, float(ncfg["bridge_rx"]), float(ncfg["bridge_ry"]))
    nose_bridge_lock = 1.0 - smoothstep((nb - 0.25) / 0.35)
    nose_bridge_lock[
        (np.abs(xx - bcx) < float(ncfg["bridge_hard_half_w"]))
        & (yy < float(ncfg["bridge_hard_y1"]))
        & (yy > float(ncfg["bridge_hard_y0"]))
    ] = 0.0

    nostrils = [(float(nx), float(ny), float(rx), float(ry)) for nx, ny, rx, ry in ncfg["nostrils"]]

    under = np.zeros((H, W), np.float32)
    for ux, uy, rx, ry in ecfg["under_eye"]:
        under = np.maximum(under, gauss(xx, yy, ux, uy, rx, ry))
    under *= (
        smoothstep((yy - float(ecfg["under_eye_top_y"])) / 6.0)
        * smoothstep((float(ecfg["under_eye_bottom_y"]) - yy) / 10.0)
    )

    brows = [(float(bx), float(by), float(rx), float(ry)) for bx, by, rx, ry in ecfg["brows"]]
    pivot_x = float(hcfg["pivot_x"])
    pivot_y = float(hcfg["pivot_y"])
    head_scale = float(hcfg.get("scale", 1.03))
    disable_frame_motion = bool(hcfg.get("disable_frame_motion", False))
    disable_synth_tongue = bool(mcfg.get("disable_synth_tongue", False))
    tongue_half_w = float(mcfg.get("tongue_half_w", 150.0))
    tongue_sheen_w = float(mcfg.get("tongue_sheen_w", 95.0))
    lip_inward_span = float(mcfg.get("lip_inward_span", 180.0))

    def _mouth_state(o: float, p: float, r: float, frame_idx: int = -1) -> tuple[np.ndarray, tuple[np.ndarray, np.ndarray, np.ndarray]]:
        if discrete_cel_jaw is not None and discrete_seq is not None:
            key = "A" if (o <= 0.001 and p <= 0.001) else discrete_seq[max(0, min(frame_idx, nframes - 1))]
            return discrete_cel_jaw.render_key(key), discrete_cel_jaw.last
        if clean_cel_jaw is not None:
            return clean_cel_jaw(o, p), clean_cel_jaw.last
        o = o * (1.0 - float(np.clip(p, 0.0, 1.0))) ** 1.5
        if hybrid_jaw is not None:
            img = hybrid_jaw(o)
        elif o <= 0.65:
            img = jaw(o / 0.65)
        else:
            u = (o - 0.65) / 0.35
            if lock_upper:
                u = float(np.clip(u, 0.0, 1.0))
            wide = m_CD(u)
            Lo = jaw.Lo * (1.0 - u) + Ld * u
            wide_stretch = float(mcfg.get("wide_stretch", 0.12))
            img = jaw(1.0 + wide_stretch * u, src_open=wide, Lo=Lo)
        if p > 0.01:
            fimg = m_F(p)
            w = float(np.clip(p, 0.0, 1.0))
            img = img * (1.0 - w) + fimg * w
        if r > 0.01:
            aimg = m_A(r)
            w = float(np.clip(r, 0.0, 1.0)) * (1.0 - float(np.clip(o / 0.3, 0.0, 1.0)))
            img = img * (1.0 - w) + aimg * w
        top, bnd, alpha = hybrid_jaw.last if hybrid_jaw is not None else jaw.last
        vis = alpha * (1.0 - float(np.clip(p, 0.0, 1.0)))
        return img, (top, bnd, vis)

    def brows_and_eyes(t: float, expr_scale: float = 1.0) -> tuple[np.ndarray, float, float]:
        quirk = eval_beats(t, quirk_beats) * expr_scale
        stern = eval_beats(t, stern_beats) * expr_scale
        brow = base * (1.0 - quirk) + cel["F"] * quirk
        brow = brow * (1.0 - stern) + cel["A"] * stern
        dx = np.zeros((H, W), np.float32)
        dy = np.zeros((H, W), np.float32)
        for k, (bx, by, rx, ry) in enumerate(brows):
            g = np.exp(-(((xx - bx) / rx) ** 2 + ((yy - by) / ry) ** 2))
            up = quirk * (9.0 if k == 1 else 5.0) - stern * 3.0
            dy -= up * g
            if k == 0:
                dx += stern * 2.0 * g
        brow = cv2.remap(brow, (xx - dx).astype(np.float32), (yy - dy).astype(np.float32),
                         cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        gx = 0.0
        for b in quirk_beats:
            if "glance_x" in b:
                gx += float(b["glance_x"]) * bump(
                    t, float(b["start"]), float(b["end"]),
                    float(b.get("attack", 0.22)), float(b.get("release", 0.22)),
                ) * expr_scale
        gy = 1.5 * stern
        if abs(gx) > 0.05 or abs(gy) > 0.05:
            shifted = cv2.remap(brow, (xx - gx).astype(np.float32), (yy - gy).astype(np.float32),
                                cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            brow = brow * (1.0 - eye_in[..., None]) + shifted * eye_in[..., None]
        return brow, quirk, stern

    def tongue(img: np.ndarray, geo: tuple[np.ndarray, np.ndarray, np.ndarray], i: int) -> np.ndarray:
        top, bnd, vis = geo
        gap = bnd - top
        cav = np.clip(vis, 0.0, 1.0) * (gap > 6.0)
        if cav.max() < 0.05:
            return img
        v = (yy - top) / np.maximum(gap, 1e-3)
        tip = float(ch6["tip"][i])
        wide = float(ch6["wide"][i])
        roll = float(ch6["roll"][i])
        raise_ = 0.95 * tip - 0.22 * wide
        xc = mouth_cx + 14.0 * roll * wide
        xw = np.exp(-(((xx - xc) / tongue_half_w) ** 2) * 1.2)
        bell = np.clip(np.sin(np.pi * np.clip(v, 0.0, 1.0)), 0.0, 1.0) ** 0.8
        src_v = v + raise_ * 0.55 * bell * xw
        src_v = src_v + 0.06 * roll * wide * bell * np.clip((xx - mouth_cx) / tongue_half_w, -1.0, 1.0)
        src_y = top + src_v * gap
        src_x = xx - 5.0 * roll * wide * bell
        warped = cv2.remap(img, src_x.astype(np.float32), src_y.astype(np.float32),
                           cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        w = cav[..., None]
        out = img * (1.0 - w) + warped * w
        ao = 1.0 - 0.38 * np.exp(-np.clip(yy - top, 0.0, None) / 7.0) * (v < 1.0)
        tv = 0.50 - 0.30 * raise_
        sheen = np.exp(-((v - tv) / 0.07) ** 2) * np.exp(-(((xx - xc) / tongue_sheen_w) ** 2))
        crease = np.exp(-(((xx - xc) / 3.0) ** 2)) * smoothstep((v - tv - 0.05) / 0.15) * (v < 0.95)
        tone = (ao * (1.0 + 0.10 * sheen) * (1.0 - 0.10 * crease))[..., None]
        return out * (1.0 - w) + out * tone * w

    def upper_face_life(img: np.ndarray, i: int, o: float, p: float, r: float, t: float, expr: bool = True) -> np.ndarray:
        es = 1.0 if expr else 0.0
        lift = float(ch6["lift"][i]) * float(np.clip(o / 0.6, 0.0, 1.0))
        pinch = max(float(p), 0.8 * float(r))
        quirk = eval_beats(t, quirk_beats) * es
        stern = eval_beats(t, stern_beats) * es
        dx = np.zeros((H, W), np.float32)
        dy = np.zeros((H, W), np.float32)
        ul_scale = float(mcfg.get("upper_lip_motion", 1.0))
        if ul_scale > 0.0:
            dy += lip_band * ul_scale * (-6.8 * lift + 5.2 * pinch)
            inward = np.clip((mouth_cx - xx) / lip_inward_span, -1.0, 1.0)
            dx += lip_band * ul_scale * (-4.4 * pinch * inward)
        if not bool(mcfg.get("disable_cheek_warp", False)):
            cheek_amt = np.clip(0.75 * lift + 0.55 * quirk + 0.35 * float(env[i]) * float(np.clip(o, 0.0, 1.0)), 0.0, 1.0)
            side = np.where(xx < mouth_cx, -1.0, 1.0).astype(np.float32)
            dx += cheek * side * 5.2 * cheek_amt
            dy += cheek * (-4.8 * cheek_amt)
            jaw_o = float(np.clip(o, 0.0, 1.1)) * (1.0 - 0.6 * float(np.clip(p, 0.0, 1.0)))
            dx += cheek_wall * side * 2.2 * jaw_o
            dy += cheek_wall * 4.2 * jaw_o
            dy += corner_dn * 2.6 * jaw_o
        fl = float(ch6["flare"][i]) * (1.0 if expr else 0.6)
        for nx, ny, rx, ry in nostrils:
            ux = (xx - nx) / rx
            uy = (yy - ny) / ry
            rr = np.sqrt(ux ** 2 + uy ** 2) + 1e-4
            ring = np.exp(-((rr - 1.0) / 0.55) ** 2)
            amp = 5.0 * fl
            dx += ring * (ux / rr) * amp * 0.9
            dy += ring * (uy / rr) * amp * 0.6
        dx *= nose_bridge_lock
        dy *= nose_bridge_lock
        sq = np.clip(stern + 0.35 * quirk, 0.0, 1.0)
        dy += under * (-4.0 * sq)
        if np.abs(dx).max() < 0.01 and np.abs(dy).max() < 0.01:
            return img
        return cv2.remap(img, (xx - dx).astype(np.float32), (yy - dy).astype(np.float32),
                         cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)

    def compose(o: float, p: float, r: float, bl: float, t: float, expr: bool = True, tilt: bool = True) -> tuple[np.ndarray, float, np.ndarray]:
        i = min(max(int(round(t * fps - 0.5)), 0), nframes - 1)
        img = base.copy()
        msrc, geo = _mouth_state(o, p, r, i)
        img = img * (1.0 - mouth_m[..., None]) + msrc * mouth_m[..., None]
        if not disable_synth_tongue:
            img = tongue(img, geo, i)
        brow, _quirk, _stern = brows_and_eyes(t, 1.0 if expr else 0.0)
        if bl > 0.001:
            bk = m_blink(bl)
            brow = brow * (1.0 - eye_m[..., None]) + bk * eye_m[..., None]
        img = img * (1.0 - eye_m[..., None]) + brow * eye_m[..., None]
        img = upper_face_life(img, i, o, p, r, t, expr)

        if disable_frame_motion:
            return img, 0.0, img.copy()

        roll = 0.4 * np.sin(2.0 * np.pi * t / 4.7)
        nod = 1.0 * np.sin(2.0 * np.pi * t / 3.8)
        shift_x = 0.0
        for b in head_nod_beats:
            nod += float(b.get("amp", 5.0)) * bump(t, float(b["start"]), float(b["end"]), float(b.get("attack", 0.16)), float(b.get("release", 0.25)))
        for b in head_tilt_beats:
            w = bump(t, float(b["start"]), float(b["end"]), float(b.get("attack", 0.30)), float(b.get("release", 0.25)))
            roll += float(b.get("roll_deg", 2.8)) * w
            shift_x += float(b.get("shift_x", -2.0)) * w
        settle = 0.0
        for b in head_settle_beats:
            w = bump(t, float(b["start"]), float(b["end"]), float(b.get("attack", 0.60)), float(b.get("release", 0.30)))
            settle = max(settle, w)
            roll += float(b.get("roll_deg", -1.0)) * w
            if "nod_amp" in b:
                nod += float(b["nod_amp"]) * w * float(smoothstep((t - float(b.get("nod_ramp_start", b["start"]))) / max(float(b.get("nod_ramp_dur", 0.4)), 1e-3)))
        nod += 2.5 * float(env[min(int(t * fps), nframes - 1)]) * (1.0 - settle)

        ang = np.deg2rad(roll)
        ca, sa = np.cos(ang), np.sin(ang)
        X = (xx - pivot_x) / head_scale
        Y = (yy - pivot_y) / head_scale
        mx = (pivot_x + ca * X + sa * Y - shift_x).astype(np.float32)
        my = (pivot_y - sa * X + ca * Y + nod).astype(np.float32)
        pre = img.copy()
        if tilt:
            img = cv2.remap(img, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        return img, float(roll), pre

    out_path = Path(a.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if getattr(a, "no_audio", False):
        ff_cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{out_w}x{out_h}", "-r", str(fps), "-i", "-",
            "-an",
            "-vf", "setsar=1,setparams=range=unknown:color_primaries=unknown:color_trc=unknown:colorspace=unknown",
            "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
            "-r", str(fps), "-fps_mode", "cfr", "-video_track_timescale", "60000",
            "-movflags", "+faststart", str(out_path),
        ]
    else:
        ff_cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{out_w}x{out_h}", "-r", str(fps), "-i", "-",
            "-i", a.audio,
            "-c:v", "libx264", "-preset", preset, "-crf", crf, "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", audio_bitrate, "-ar", audio_rate,
            "-movflags", "+faststart", "-shortest", str(out_path),
        ]
    ff = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=safe_env(), shell=False)
    assert ff.stdin is not None

    log: list[dict[str, Any]] = []
    pre_cache: dict[int, np.ndarray] = {}
    iD = int(np.argmax(opn))
    iH = max(range(nframes), key=lambda k: float(ch6["tip"][k]) * min(float(opn[k]), 0.7))
    iF = int(np.argmax(pur))
    iN = int(np.argmax(ch6["flare"]))
    stern_arr = np.array([eval_beats((k + 0.5) / fps, stern_beats) for k in range(nframes)], np.float32)
    iS = int(np.argmax(stern_arr)) if stern_arr.max() > 0 else min(nframes - 1, int(0.8 * nframes))
    cache_keys = set([iD, iH, iF, iN, iS] + list(range(0, nframes, 15)))

    for i in range(nframes):
        t = (i + 0.5) / fps
        bl = blink_curve(t, blinks, blink_close_s, blink_hold_s, blink_open_s)
        img, roll, pre = compose(float(opn[i]), float(pur[i]), float(prs[i]), bl, t)
        frame = img[crop_y0:crop_y0 + crop_h, crop_x0:crop_x0 + crop_w]
        rgb = cv2.cvtColor(np.clip(frame, 0, 255).astype(np.uint8), cv2.COLOR_BGR2RGB)
        fr = Image.fromarray(rgb).resize((out_w, out_h), Image.LANCZOS)
        ff.stdin.write(fr.tobytes())
        entry = dict(
            frame=i, t=round(t, 3), cue=vals[i],
            open=round(float(opn[i]), 3), pursed=round(float(pur[i]), 3),
            press=round(float(prs[i]), 3), blink=round(bl, 2), roll=round(roll, 2),
        )
        if discrete_seq is not None:
            entry["cel"] = discrete_seq[i]
        log.append(entry)
        if i in cache_keys:
            pre_cache[i] = pre

    ff.stdin.close()
    ff_err = ff.stderr.read().decode("utf-8", errors="replace") if ff.stderr else ""
    rc = ff.wait()
    if rc != 0:
        print(f"ERROR: ffmpeg exited {rc}: {ff_err.strip()}", file=sys.stderr)
        return 2

    t_render = time.time() - t0
    if not a.no_performance_json:
        perf_path = Path(a.performance_json) if a.performance_json else Path(f"{out_path.with_suffix('')}-performance.json")
        perf_path.parent.mkdir(parents=True, exist_ok=True)
        with open(perf_path, "w", encoding="utf-8") as fh:
            json.dump(log, fh)
    if a.raw_performance_out:
        raw_path = Path(a.raw_performance_out)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        with open(raw_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(log, fh, indent=1)
            fh.write("\n")

    # Verification on key frames + stride 15
    def pre_at(k: int, closed: bool = False) -> np.ndarray:
        t = (k + 0.5) / fps
        if closed:
            return compose(0.0, 0.0, 0.0, blink_curve(t, blinks, blink_close_s, blink_hold_s, blink_open_s), t, tilt=False)[2]
        return pre_cache[k]

    bx0, by0, bx1, by1 = [int(v) for v in ncfg["bridge_verify_box"]]
    bridge = np.zeros((H, W), bool)
    bridge[by0:by1, bx0:bx1] = True

    worst = 0.0
    for k in sorted(cache_keys):
        dd = np.abs(pre_at(k) - pre_at(k, closed=True)).max(axis=2)
        worst = max(worst, float(dd[bridge].max()) if bridge.any() else 0.0)
    print(f"NOSE BRIDGE worst over {len(cache_keys)} checked frames = {worst:.3f}")

    if a.sheet:
        dD = np.abs(pre_at(iD) - pre_at(iD, closed=True)).max(axis=2)
        panels = [
            (f"(1) D wide open + tongue t={(iD+0.5)/fps:.2f}", pre_at(iD)),
            (f"(2) H/L tongue tip raised t={(iH+0.5)/fps:.2f}", pre_at(iH)),
            (f"(3) F pursed + upper-lip pucker t={(iF+0.5)/fps:.2f}", pre_at(iF)),
            (f"(4) nostril flare peak t={(iN+0.5)/fps:.2f}", pre_at(iN)),
            (f"(5) stern/end frame t={(iS+0.5)/fps:.2f}", pre_at(iS)),
            ("(6) abs(D - closed, same expr) x4 [pre-tilt]", np.clip(dD * 4.0, 0, 255)[..., None].repeat(3, 2)),
        ]
        sx0, sy0, sx1, sy1 = [int(v) for v in cfg.get("sheet_crop", [0, 0, W, H])]
        pw = 540
        ph = max(64, int(pw * (sy1 - sy0) / max(sx1 - sx0, 1)))
        sheet = Image.new("RGB", (3 * pw, 2 * (ph + 36)), (18, 22, 30))
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
        except Exception:
            font = ImageFont.load_default()
        for n, (label, im) in enumerate(panels):
            crop = im[sy0:sy1, sx0:sx1]
            c = Image.fromarray(cv2.cvtColor(np.clip(crop, 0, 255).astype(np.uint8), cv2.COLOR_BGR2RGB)).resize((pw, ph), Image.LANCZOS)
            cx = (n % 3) * pw
            cy = (n // 3) * (ph + 36)
            sheet.paste(c, (cx, cy + 36))
            draw.text((cx + 10, cy + 7), label, fill=(232, 184, 75), font=font)
        sheet_path = Path(a.sheet)
        sheet_path.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(str(sheet_path))

    print(f"OK: wrote {out_path} ({nframes} frames @ {fps} fps) in {t_render:.1f}s (total {time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
